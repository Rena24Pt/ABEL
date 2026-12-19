"""Tests for saved chats in the agent: saving, what being saved means, opening one again."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from abel_core import outgoing
from abel_core.agent import Agent, build_registry
from abel_core.audit import AuditLog
from abel_core.chats import Chats, ChatsError
from abel_core.memory import Memory
from abel_core.permissions import Policy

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
    assert prompt.count("Never ask before adding notes") == 1  # there, and nowhere above her own rules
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


# --- opening a chat again, starting one in a folder, the summary of the older part ----------------------

from abel_core.brains import BrainError  # noqa: E402

from test_trust import make as make_session  # noqa: E402

BRAINS = """
[brains.local]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.far]
kind = "tools"
url = "https://models.example.org/v1"
location = "remote"
model = "far-1"

[brains.claude]
kind = "claude-code"
"""


@pytest.fixture
def with_brains(home, tmp_path, store, memory):
    """An agent built by a session with a local brain, a remote chat brain and a cloud agent."""

    def _make(*script, answer: bool = True):
        cfg = tmp_path / "policy.toml"
        cfg.write_text('[local_only]\npaths = ["~/Vault"]\n')
        policy = Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)
        session, agent, _, made = make_session(tmp_path, policy, BRAINS, *script, answer=answer)
        session.memory = session.chats = None
        agent.memory, agent.chats = memory, store
        return session, agent, made

    return _make


def sent_after(agent: Agent, start: int) -> str:
    return json.dumps(agent.llm.calls[start:])


def test_an_opened_chat_continues_where_it_stopped(make, store, tmp_path) -> None:
    chat = store.create("Subnets", None, [("what is a subnet?", "A range of addresses, sir."), ("and a mask?", "It marks the range.")], local_only=False)
    agent = make(text("As I said: a range."))
    assert agent.open_chat(chat.id).id == chat.id and agent.saved.id == chat.id and len(agent.history) == 2
    agent.handle("remind me")
    messages = agent.llm.calls[-1]["messages"]
    assert [m["content"] for m in messages[1:]] == ["what is a subnet?", "A range of addresses, sir.", "and a mask?", "It marks the range.", "remind me"]
    assert [t.question for t in store.turns(chat.id)] == ["what is a subnet?", "and a mask?", "remind me"]
    opened = events(tmp_path, "chat_opened")
    assert len(opened) == 1 and (opened[0]["chat"], opened[0]["turns"]) == (chat.id, 2) and "Subnets" not in json.dumps(opened)


def test_opening_a_chat_ends_the_current_conversation(make, store, memory) -> None:
    chat = store.create("Old", None, [("q", "a")], local_only=False)
    agent = make(text("Fine."), text("The user plans to repaint the fence on Saturday."))
    agent.handle("I will repaint the fence on Saturday")
    agent.open_chat(chat.id)
    assert [n.text for n in memory.chat_notes()] == ["The user plans to repaint the fence on Saturday."]  # the ordinary one was noted
    assert "repaint" not in json.dumps(agent.history)
    other = store.create("Other", None, [("x", "y")], local_only=False)
    calls_before = len(agent.llm.calls)
    agent.open_chat(other.id)
    assert len(agent.llm.calls) == calls_before and len(memory.chat_notes()) == 1  # leaving a saved chat writes no note


def test_nothing_of_another_chat_reaches_the_model(make, store, memory) -> None:
    memory.add_chat_note("They talked about the maple plan in general.")
    a = store.create("A", None, [("tell me the walnut plan", "The walnut plan is ready.")], local_only=False)
    store.set_summary(a.id, "Earlier they discussed the walnut budget.", 0)
    b = store.create("B", None, [("tell me the teal plan", "The teal plan is ready.")], local_only=False)
    agent = make(text("Walnut it is."), text("Teal it is."))
    agent.open_chat(a.id)
    agent.handle("go on")
    assert "walnut budget" in last_prompt(agent)
    start = len(agent.llm.calls)
    agent.open_chat(b.id)
    agent.handle("go on")
    after = sent_after(agent, start)
    assert "teal" in after and "walnut" not in after and "maple" not in after


def test_a_missing_chat_or_no_store_is_an_error_and_the_conversation_stays(make, store) -> None:
    agent = make(text("One."))
    agent.handle("hello")
    with pytest.raises(ChatsError) as missing:
        agent.open_chat(99)
    assert missing.value.code == "not_found" and len(agent.history) == 1  # nothing was ended for a chat that is not there
    agent.chats = None
    with pytest.raises(ChatsError):
        agent.open_chat(1)


def test_a_local_only_chat_is_refused_on_a_brain_that_is_not_on_this_machine(with_brains, store) -> None:
    store.add_folder("away")
    store.set_folder("away", brain="far")
    chat = store.create("Diary talk", None, [("what is in my diary?", "Private thoughts, sir.")], local_only=True)
    session, agent, _ = with_brains()
    agent.open_chat(chat.id)  # on the local brain it opens
    assert agent.saved.id == chat.id and agent._local_only_seen is True  # and nothing of it can be sent out, as after reading the vault
    store.move(chat.id, "away")  # moved into a folder whose brain is on another machine
    asked_before = len(agent.confirmer.requests)
    with pytest.raises(ChatsError) as refused:
        agent.open_chat(chat.id)
    assert refused.value.code == "local_only" and len(agent.confirmer.requests) == asked_before and agent.brain.name == "local"  # refused before any switch
    store.move(chat.id, None)
    session.switch(agent, "far")
    with pytest.raises(ChatsError) as away:
        agent.open_chat(chat.id)
    assert away.value.code == "local_only" and agent.saved is None


def test_a_folders_brain_is_switched_to_and_asks_as_its_profile_says(with_brains, store) -> None:
    store.add_folder("away")
    store.set_folder("away", brain="far", instructions="Be brief.")
    chat = store.create("Far talk", "away", [("q", "a")], local_only=False)
    session, agent, made = with_brains()
    agent.open_chat(chat.id)
    assert agent.brain.name == "far" and agent.off_machine is True and len(agent.confirmer.requests) == 1
    assert agent.saved.id == chat.id and agent.chat_folder.name == "away" and agent.history == [("q", "a")]
    session, agent, made = with_brains(answer=False)
    with pytest.raises(BrainError):
        agent.open_chat(chat.id)
    assert agent.brain.name == "local" and agent.saved is None  # still on the old brain


def test_a_new_conversation_after_a_folders_brain_goes_back_to_the_brain_before(with_brains, store) -> None:
    store.add_folder("away")
    store.set_folder("away", brain="far")
    chat = store.create("Far talk", "away", [("q", "a")], local_only=False)
    session, agent, _ = with_brains()
    agent.open_chat(chat.id)
    assert agent.brain.name == "far"
    agent.new_conversation()
    assert agent.brain.name == "local" and agent.history == [] and agent.saved is None
    agent.open_chat(chat.id)
    assert "new conversation" in say(agent, "/chats new").lower() and agent.brain.name == "local", "a plain new chat goes back too"
    agent.new_conversation()
    assert agent.brain.name == "local"
    # A brain chosen by name stays: only the folder's own goes.
    agent.open_chat(chat.id)
    session.switch(agent, "far")
    agent.new_conversation()
    assert agent.brain.name == "far"


def test_a_folder_whose_brain_is_gone_or_is_a_cloud_agent_says_so(with_brains, store, make) -> None:
    store.add_folder("gone")
    store.set_folder("gone", brain="nosuch")
    store.add_folder("agent")
    store.set_folder("agent", brain="claude")
    session, agent, _ = with_brains(text("One."))
    agent.handle("hello")
    for folder in ("gone", "agent"):
        chat = store.create(folder, folder, [("q", "a")], local_only=False)
        with pytest.raises(ChatsError) as refused:
            agent.open_chat(chat.id)
        assert refused.value.code == "no_brain" and folder in str(refused.value) and len(agent.history) == 1  # the conversation was not ended for it
        with pytest.raises(ChatsError):
            agent.new_chat_in(folder)
    plain = make()  # an agent without brain profiles: a folder that wants a brain cannot be served
    with pytest.raises(ChatsError) as no_session:
        plain.new_chat_in("gone")
    assert no_session.value.code == "no_brain"


def test_a_chat_started_in_a_folder_is_saved_from_its_first_turn_with_the_folders_instructions(make, store, tmp_path) -> None:
    store.add_folder("teacher")
    store.set_folder("teacher", instructions="You are my networking teacher. Quiz me.")
    agent = make(text("Lesson one."), text("Lesson two."))
    assert agent.new_chat_in("teacher").name == "teacher" and store.chats() == [] and agent.saved is None
    agent.handle("teach me about subnets")
    assert last_prompt(agent).endswith("You are my networking teacher. Quiz me.")
    saved = store.chats("teacher")
    assert len(saved) == 1 and saved[0].title == "teach me about subnets" and saved[0].turns == 1 and agent.saved.id == saved[0].id
    agent.handle("go on")
    assert store.get(saved[0].id).turns == 2 and len(store.chats()) == 1
    assert len(events(tmp_path, "chat_saved")) == 1


def test_a_folder_chosen_and_then_left_creates_no_empty_chat(make, store) -> None:
    store.add_folder("teacher")
    agent = make(text("One."))
    agent.new_chat_in("teacher")
    agent.reset()
    agent.handle("hello")
    assert store.chats() == [] and agent.chat_folder is None
    with pytest.raises(ChatsError) as missing:
        agent.new_chat_in("nosuch")
    assert missing.value.code == "not_found"


def long_chat(make, store, *extra, turns: int = 9):
    agent = make(*[text(f"Answer number {n}, with some words to take up room.") for n in range(turns)], *extra, max_history_chars=130)
    agent.handle("question 0 about the walnut plan")
    chat = agent.save_chat()
    return agent, chat


def test_a_long_chat_gets_a_summary_of_what_no_longer_fits(make, store, tmp_path) -> None:
    agent, chat = long_chat(make, store, text("They discussed the walnut plan at length."), turns=8)
    for n in range(1, 8):
        agent.handle(f"question {n}")
    assert store.get(chat.id).summary == "They discussed the walnut plan at length." and store.get(chat.id).summarised >= 6
    summary_call = agent.llm.calls[-1]["messages"]
    assert "summar" in summary_call[0]["content"].lower() and "question 0 about the walnut plan" in summary_call[1]["content"]
    assert len(events(tmp_path, "chat_summarised")) == 1
    reopened = make(text("Indeed."), max_history_chars=130)  # another day, the same small window
    reopened.open_chat(chat.id)
    reopened.handle("where were we?")
    prompt = last_prompt(reopened)
    assert "Earlier in this conversation (a summary of the part you can no longer see):\nThey discussed the walnut plan at length." in prompt
    assert "question 0 about the walnut plan" not in json.dumps(reopened.llm.calls[-1]["messages"][1:])  # the old turns themselves are not sent


def test_a_summary_on_a_priced_brain_is_counted(make, store, tmp_path) -> None:
    from types import SimpleNamespace

    agent, _ = long_chat(make, store, text("They discussed the walnut plan."), turns=8)
    agent.off_machine = True  # Session.switch sets both the location and this flag
    agent.brain = SimpleNamespace(name="paid", location="remote", usd_per_mtok_in=3.0, usd_per_mtok_out=15.0, budget_per_request=None)
    for n in range(1, 8):
        agent.handle(f"question {n}")
    assert len(events(tmp_path, "chat_summarised")) == 1
    summary = [e for e in events(tmp_path, "model_call") if e.get("purpose") == "summary"]
    assert len(summary) == 1 and summary[0]["cost_usd"] > 0 and summary[0]["brain"] == "paid"


def test_the_summary_is_not_rewritten_on_every_turn(make, store) -> None:
    agent, chat = long_chat(make, store, text("First summary."), text("Answer 8."), text("Answer 9."), turns=8)
    for n in range(1, 8):
        agent.handle(f"question {n}")
    calls_after_summary = len(agent.llm.calls)
    agent.handle("question 8")
    agent.handle("question 9")
    assert len(agent.llm.calls) == calls_after_summary + 2 and store.get(chat.id).summary == "First summary."  # two answers, no new summary yet


@pytest.mark.parametrize("bad", ["raise", "tool", "empty"])
def test_a_summary_that_fails_changes_nothing(make, store, bad) -> None:
    extra = {"raise": RuntimeError("model went away"), "tool": calls(("read_file", {"path": "/x"})), "empty": text("   ")}[bad]
    agent, chat = long_chat(make, store, extra, turns=8)
    replies = [agent.handle(f"question {n}") for n in range(1, 8)]
    assert all(r.text.startswith("Answer number") for r in replies) and store.get(chat.id).summary == "" and store.get(chat.id).turns == 8
    assert agent.saved is not None and agent.chat_stopped is None


def test_the_summary_is_blanked_and_cut(make, store) -> None:
    agent, chat = long_chat(make, store, text(f"They shared {FAKE}. " + "More words. " * 200), turns=8)
    for n in range(1, 8):
        agent.handle(f"question {n}")
    summary = store.get(chat.id).summary
    assert FAKE not in summary and outgoing.BLANK in summary and len(summary) <= 800


# --- the commands: /save, /chats, /folder ------------------------------------------------------------------

from abel_core import chat_commands, commands  # noqa: E402


def say(agent: Agent, line: str) -> str:
    return commands.run_text_command(agent, line)


def test_save_keeps_the_conversation_and_a_title_renames_it(make, store) -> None:
    agent = make(text("One."))
    assert "nothing to save" in say(agent, "/save").lower()
    agent.handle("how do subnets work?")
    answer = say(agent, "/save")
    assert "Saved as chat 1" in answer and "how do subnets work?" in answer and store.get(1).turns == 1
    assert "Subnet basics" in say(agent, "/save Subnet basics, part one") and store.get(1).title == "Subnet basics, part one"
    assert "chat 1" in say(agent, "/save") and len(store.chats()) == 1


def test_chats_lists_folders_and_chats(make, store) -> None:
    agent = make()
    assert "no saved chats" in say(agent, "/chats").lower()
    store.add_folder("networking")
    store.create("Subnets", "networking", [("q", "a"), ("q2", "a2")], local_only=False)
    store.create("Loose talk", None, [("q", "a")], local_only=True)
    listed = say(agent, "/chats")
    assert "networking" in listed and "1  Subnets" in listed and "2  Loose talk" in listed and "2 turns" in listed and "local-only" in listed
    assert listed.index("Loose talk") < listed.index("networking") or listed.index("networking") < listed.index("Loose talk")
    assert "/chats open" in listed


def test_chats_open_resumes_and_says_what_it_opened(make, store) -> None:
    store.create("Subnets", None, [("what is a subnet?", "A range, sir.")], local_only=False)
    agent = make(text("Indeed."))
    answer = say(agent, "/chats open 1")
    assert "chat 1" in answer and "Subnets" in answer and agent.saved.id == 1
    agent.handle("go on")
    assert store.get(1).turns == 2
    for bad in ["/chats open 99", "/chats open x", "/chats open", "/chats open 1 2", "/chats open -1"]:
        reply = say(agent, bad)
        assert "no saved chat" in reply.lower() or "usage" in reply.lower(), bad


def test_chats_new_starts_in_a_folder_or_plainly(make, store) -> None:
    store.add_folder("teacher")
    agent = make(text("One."), text("NOTHING"), text("Two."))  # the middle one: the ordinary conversation is offered for a note when it ends
    agent.handle("hello")
    assert "teacher" in say(agent, "/chats new teacher") and agent.chat_folder.name == "teacher" and agent.history == []
    agent.handle("teach me")
    assert len(store.chats("teacher")) == 1
    assert "new conversation" in say(agent, "/chats new").lower() and agent.saved is None and agent.chat_folder is None
    assert "no folder" in say(agent, "/chats new nosuch").lower()


def test_rename_move_and_delete_a_chat(make, store, tmp_path) -> None:
    store.add_folder("work")
    store.create("First", None, [("q", "a")], local_only=False)
    agent = make()
    assert "A better name" in say(agent, "/chats rename 1 A better name") and store.get(1).title == "A better name"
    assert "work" in say(agent, "/chats move 1 work") and store.get(1).folder == "work"
    assert "unsorted" in say(agent, "/chats move 1 unsorted").lower() and store.get(1).folder is None
    assert "no folder" in say(agent, "/chats move 1 nosuch").lower()
    asked = say(agent, "/chats delete 1")
    assert "A better name" in asked and "/chats delete 1 sure" in asked and len(store.chats()) == 1, "typed, it says which and waits"
    assert "Deleted chat 1" in say(agent, "/chats delete 1 sure") and store.chats() == []
    for bad in ["/chats rename 1", "/chats rename x y", "/chats move 1", "/chats delete", "/chats delete 1", "/chats dance", "/chats choose 1", "/chats in work"]:
        reply = say(agent, bad).lower()
        assert "usage" in reply or "no saved chat" in reply, bad
    logged = json.dumps([e for kind in ("chat_renamed", "chat_moved", "chat_deleted") for e in events(tmp_path, kind)])
    assert len(events(tmp_path, "chat_deleted")) == 1 and "better name" not in logged and "First" not in logged


def test_deleting_or_moving_the_open_chat(make, store) -> None:
    store.add_folder("teacher")
    store.set_folder("teacher", instructions="Quiz me.")
    store.create("Open one", None, [("q", "a")], local_only=False)
    agent = make(text("One."), text("Two."))
    agent.open_chat(1)
    assert "teacher" in say(agent, "/chats move 1 teacher") and agent.chat_folder.name == "teacher" and agent.saved.folder == "teacher"
    agent.handle("go on")
    assert last_prompt(agent).endswith("Quiz me.") and store.get(1).turns == 2  # the new folder's instructions apply from the next turn
    answer = say(agent, "/chats delete 1 sure")
    assert "this chat" in answer.lower() and agent.saved is None and agent.chat_folder is None
    agent.handle("still here?")
    assert store.chats() == [] and agent.chat_stopped is None  # nothing is stored any more, and nothing went wrong


def test_folder_commands(make, store, tmp_path) -> None:
    agent = make()
    assert "no folders" in say(agent, "/folder").lower()
    assert "networking" in say(agent, "/folder add networking") and [f.name for f in store.folders()] == ["networking"]
    assert "already" in say(agent, "/folder add networking")
    for bad in ["/folder add two words", "/folder add unsorted", "/folder add none", "/folder add ../x", "/folder add"]:
        reply = say(agent, bad).lower()
        assert "one word" in reply or "usage" in reply, bad
    assert "set" in say(agent, "/folder instructions networking You are my teacher.  Quiz me after each topic.").lower()
    assert store.folder("networking").instructions == "You are my teacher.  Quiz me after each topic."
    assert "2000" in say(agent, "/folder instructions networking " + "x" * 2001) and store.folder("networking").instructions.startswith("You are")
    listed = say(agent, "/folder")
    assert "networking" in listed and "You are my teacher." in listed
    assert "cleared" in say(agent, "/folder instructions networking none").lower() and store.folder("networking").instructions == ""
    assert "net2" in say(agent, "/folder rename networking net2") and store.folders()[0].name == "net2"
    store.create("In it", "net2", [("q", "a")], local_only=False)
    answer = say(agent, "/folder delete net2")
    assert "1 chat" in answer and "unsorted" in answer.lower() and store.folders() == [] and store.get(1).folder is None
    kinds = [e["event"] for e in map(json.loads, (tmp_path / "audit.jsonl").read_text().splitlines())]
    assert {"folder_added", "folder_changed", "folder_deleted"} <= set(kinds) and "Quiz me" not in (tmp_path / "audit.jsonl").read_text()


def test_a_folders_brain_must_be_a_chat_brain_that_exists(with_brains, store) -> None:
    session, agent, _ = with_brains()
    store.add_folder("away")
    assert "far" in say(agent, "/folder brain away far") and store.folder("away").brain == "far"
    for bad, why in [("claude", "cloud agent"), ("nosuch", "no brain")]:
        assert why in say(agent, f"/folder brain away {bad}").lower() and store.folder("away").brain == "far"
    assert "brain in use" in say(agent, "/folder brain away none").lower() and store.folder("away").brain is None
    assert "usage" in say(agent, "/folder brain away").lower() and "no folder" in say(agent, "/folder brain nosuch far").lower()


def test_opening_a_local_only_chat_on_a_remote_brain_is_refused_in_words(with_brains, store) -> None:
    session, agent, _ = with_brains()
    store.create("Diary talk", None, [("q", "a")], local_only=True)
    session.switch(agent, "far")
    assert "on this machine" in say(agent, "/chats open 1") and agent.saved is None


def test_the_commands_are_listed_and_explained() -> None:
    names = [name for name, _, _ in commands.COMMANDS]
    assert {"/save", "/chats", "/folder"} <= set(names) and all(word in commands.HELP for word in ("/save", "/chats", "/folder"))
    from abel_core import guide

    topic = guide.topics()["chats"]
    for word in ("/save", "/chats", "/folder", "local-only", "instructions", "not stored"):
        assert word in topic, word
    assert chat_commands.USAGE.count("\n") >= 8


def test_without_a_store_the_commands_say_so(make) -> None:
    agent = make()
    agent.chats = None
    for line in ("/save", "/chats", "/folder", "/chats open 1", "/folder add x"):
        assert "not set up" in say(agent, line).lower(), line


# --- found in review ------------------------------------------------------------------------------------


def test_the_default_title_is_blanked_before_it_is_cut(make, store) -> None:
    agent = make(text("One."))
    agent.handle("x" * 45 + f" my key {FAKE} is this one")  # the key starts before character 60 and ends after it
    chat = agent.save_chat()
    assert "sk-ant" not in chat.title and b"sk-ant" not in store.path.read_bytes() and len(chat.title) <= 60


def test_a_chat_that_was_saved_never_ends_up_in_the_general_notes(make, store, memory) -> None:
    agent = make(text("One."), text("Two."), text("Three."))
    agent.handle("I am planning a surprise walnut party")
    agent.save_chat()
    agent.handle("keep it between us")
    say(agent, "/chats delete 1 sure")  # "gone for good"
    agent.handle("one more thing")
    calls_before = len(agent.llm.calls)
    agent.reset()
    assert memory.chat_notes() == [] and len(agent.llm.calls) == calls_before  # no note is written from it, and the model is not asked for one
    fresh = make(text("Hello."), text("The user said hello and asked about tea."))
    fresh.handle("hello, and what about tea?")
    fresh.reset()
    assert len(memory.chat_notes()) == 1  # an ordinary conversation is noted as always


def test_a_chat_whose_saving_stopped_stays_apart_too(make, store, memory) -> None:
    agent = make(text("One."), text("Two."))
    agent.handle("the walnut plan")
    agent.save_chat()
    os.chmod(store.path, 0o400)
    os.chmod(store.path.parent, 0o500)
    try:
        agent.handle("more of it")
    finally:
        os.chmod(store.path.parent, 0o700)
        os.chmod(store.path, 0o600)
    assert agent.saved is None
    calls_before = len(agent.llm.calls)
    agent.reset()
    assert memory.chat_notes() == [] and len(agent.llm.calls) == calls_before


def test_a_summary_that_failed_is_not_tried_again_on_every_turn(make, store) -> None:
    answers = [text(f"Answer number {n}, with some words to take up room.") for n in range(20)]
    script = answers[:8] + [text("   ")] + answers[8:]  # the first summary comes back empty
    agent = make(*script, max_history_chars=130)
    agent.handle("question 0")
    agent.save_chat()
    for n in range(1, 12):
        agent.handle(f"question {n}")
    summary_calls = [c for c in agent.llm.calls if "running summary" in c["messages"][0]["content"]]
    assert len(summary_calls) == 1  # 12 turns: one try, and the next only after six more turns have left the window


def test_a_declined_switch_costs_nothing(with_brains, store) -> None:
    store.add_folder("away")
    store.set_folder("away", brain="far")
    chat = store.create("Far talk", "away", [("q", "a")], local_only=False)
    session, agent, _ = with_brains(text("One."), answer=False)
    agent.handle("hello")
    with pytest.raises(BrainError):
        agent.open_chat(chat.id)
    assert agent.brain.name == "local" and agent.history == [("hello", "One.")] and agent.saved is None  # the conversation is still there
    with pytest.raises(BrainError):
        agent.new_chat_in("away")
    assert agent.history == [("hello", "One.")] and agent.chat_folder is None


def test_opening_a_chat_on_a_brain_elsewhere_says_that_its_history_goes_there(with_brains, store) -> None:
    store.add_folder("away")
    store.set_folder("away", brain="far")
    store.create("Far talk", "away", [("q", "a")], local_only=False)
    store.create("Near talk", None, [("q", "a")], local_only=False)
    session, agent, _ = with_brains()
    answer = say(agent, "/chats open 1")
    assert "far" in answer and "not on this machine" in answer and "earlier turns" in answer
    session.switch(agent, "local")
    assert "not on this machine" not in say(agent, "/chats open 2")
