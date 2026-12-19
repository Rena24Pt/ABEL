"""Tests for per-brain trust: how often a brain asks, what it may read, and the rest brain."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from abel_core.audit import AuditLog
from abel_core.brains import BrainError, Brains, _settings_of, prepare_brain
from abel_core.cloud import CloudConfig, CloudResult, CloudService
from abel_core.context import Context
from abel_core.ipc import IpcServer
from abel_core.permissions import Policy
from abel_core.rest import LOOKS_TO_WAKE
from abel_core.session import Session
from abel_core.tools import ToolError
from abel_core.tools.base import ConfirmRequest

from fakes import FakeLLM, calls, text
from test_ipc import Client

BRAINS = """
[defaults]
chat = "main"
cloud = "claude"

[brains.main]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.claude]
kind = "claude-code"
model = "sonnet"

[brains.trusted]
kind = "claude-code"
model = "haiku"
ask = "never"

[brains.once]
kind = "claude-code"
ask = "session"

[brains.far]
kind = "tools"
url = "https://models.example.org/v1"
location = "remote"

[brains.far-trusted]
kind = "tools"
url = "https://models.example.org/v1"
location = "remote"
ask = "never"

[brains.far-once]
kind = "tools"
url = "https://models.example.org/v1"
location = "remote"
ask = "session"
"""


def load(tmp_path: Path, body: str = BRAINS) -> Brains:
    path = tmp_path / "brains.toml"
    path.write_text(body)
    return Brains.load(config_path=path, env={})


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    for folder in ["Vault", "project/src", "Other", ".ssh"]:
        (home / folder).mkdir(parents=True)
    (home / "Vault/diary.md").write_text("private thoughts\n")
    (home / "project/readme.md").write_text("the project\n")
    (home / "Other/else.txt").write_text("something else\n")
    (tmp_path / "etc").mkdir()
    return home


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    cfg = tmp_path / "policy.toml"
    cfg.write_text('[local_only]\npaths = ["~/Vault"]\n')
    return Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)


class Recorder:
    def __init__(self, answer=True) -> None:
        self.answer, self.requests = answer, []

    def confirm(self, request: ConfirmRequest):
        self.requests.append(request)
        return self.answer


class Backend:
    name = "fake"
    modes = ("read_only", "workspace")

    def __init__(self, answer: str = "From the cloud.") -> None:
        self.requests, self.answer = [], answer

    def run(self, request):
        self.requests.append(request)
        return CloudResult(self.answer, True, session_id="s1", cost_usd=0.01, turns=1, duration_ms=5, model=request.model)


def make(tmp_path: Path, policy: Policy, body: str = BRAINS, *script, answer=True, **config):
    brains, audit, backend = load(tmp_path, body), AuditLog(tmp_path / "audit.jsonl"), Backend()
    cloud = CloudService(policy, CloudConfig(**config), backend, audit, brains=brains)
    made: dict[str, FakeLLM] = {}

    def llm_for(brain):
        made[brain.name] = FakeLLM(*script) if script else FakeLLM(text(f"hello from {brain.name}"))
        return made[brain.name]

    session = Session(policy=policy, audit=audit, brains=brains, context=Context(), cloud=cloud, llm_factory=llm_for)
    agent = session.agent()
    agent.confirmer = Recorder(answer)
    return session, agent, backend, made


def events(tmp_path: Path, kind: str) -> list[dict]:
    return [e for e in map(json.loads, (tmp_path / "audit.jsonl").read_text().splitlines()) if e.get("event") == kind]


# --- the settings ----------------------------------------------------------------------------


def test_trust_is_strict_by_default_and_set_per_brain(tmp_path: Path) -> None:
    brains = load(tmp_path)
    assert (brains.all["claude"].ask, brains.all["claude"].local_only, brains.all["claude"].folders) == ("always", False, ())
    assert brains.all["far"].ask == "always"
    assert brains.all["trusted"].ask == "never" and brains.all["once"].ask == "session"
    assert brains.rest is None


@pytest.mark.parametrize("addition", [
    '[brains.x]\nkind = "claude-code"\nask = "sometimes"',
    '[brains.x]\nkind = "claude-code"\nask = true',
    '[brains.x]\nkind = "claude-code"\nlocal_only = "yes"',
    '[brains.x]\nkind = "claude-code"\nfolders = "~/project"',
    '[brains.x]\nkind = "claude-code"\nfolders = []',
    '[brains.x]\nkind = "claude-code"\nfolders = ["project"]',                    # not from / or ~/
    '[brains.x]\nkind = "claude-code"\nfolders = ["~/a\\nask = \\"never\\""]',
    '[brains.x]\nkind = "claude-code"\nfolders = [' + ", ".join(['"~/p"'] * 9) + "]",
    '[brains.x]\nkind = "claude-code"\ntrust = "full"',                           # no such key
    '[brains.x]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\nask = "never"',   # this machine: nothing to ask about
    '[brains.x]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\nlocal_only = true',
])  # fmt: skip
def test_bad_trust_settings_are_errors_not_guesses(tmp_path: Path, addition: str) -> None:
    with pytest.raises(BrainError):
        load(tmp_path, BRAINS + "\n" + addition + "\n")


def test_the_rest_brain_is_a_brain_elsewhere(tmp_path: Path) -> None:
    assert load(tmp_path, BRAINS.replace('cloud = "claude"', 'cloud = "claude"\nrest = "trusted"')).rest == "trusted"
    assert load(tmp_path, BRAINS.replace('cloud = "claude"', 'cloud = "claude"\nrest = "far-trusted"')).rest == "far-trusted"
    for bad in ["main", "nobody"]:  # the local model is what rests; an unknown name is a mistake
        with pytest.raises(BrainError):
            load(tmp_path, BRAINS.replace('cloud = "claude"', f'cloud = "claude"\nrest = "{bad}"'))


def test_trust_settings_survive_being_written_back(tmp_path: Path) -> None:
    brains = load(tmp_path, BRAINS + '\n[brains.audit]\nkind = "claude-code"\nask = "session"\nfolders = ["~/project"]\nlocal_only = true\n')
    assert _settings_of(brains.all["audit"]) == {"kind": "claude-code", "ask": "session", "folders": ["~/project"], "local_only": True}
    assert "ask" not in _settings_of(brains.all["claude"])
    _, block, after = prepare_brain(brains, "new", {"kind": "claude-code", "ask": "never", "local_only": True, "folders": ["~/project"]})
    assert 'ask = "never"' in block and "local_only = true" in block and after.all["new"].local_only is True


# --- a chat brain elsewhere --------------------------------------------------------------------


def test_switching_to_a_remote_brain_asks_as_its_profile_says(tmp_path: Path, policy: Policy) -> None:
    session, agent, _, _ = make(tmp_path, policy)
    asked = agent.confirmer.requests
    session.switch(agent, "far")
    session.switch(agent, "main")
    session.switch(agent, "far")
    assert len(asked) == 2  # always: every time
    session.switch(agent, "far-once")
    session.switch(agent, "main")
    session.switch(agent, "far-once")
    assert len(asked) == 3  # session: the first time only
    session.switch(agent, "far-trusted")
    assert len(asked) == 3 and agent.brain.name == "far-trusted"  # never


def test_a_no_is_still_a_no_and_is_not_remembered_as_a_yes(tmp_path: Path, policy: Policy) -> None:
    session, agent, _, _ = make(tmp_path, policy, answer=False)
    with pytest.raises(BrainError):
        session.switch(agent, "far-once")
    agent.confirmer = Recorder(True)
    session.switch(agent, "far-once")
    assert len(agent.confirmer.requests) == 1 and agent.brain.name == "far-once"  # asked again, because it was refused before


def test_a_trusted_remote_brain_still_does_not_see_local_only_folders_unless_its_profile_opens_them(tmp_path: Path, policy: Policy, home: Path) -> None:
    body = BRAINS + '\n[brains.vault-reader]\nkind = "tools"\nurl = "https://models.example.org/v1"\nlocation = "remote"\nask = "never"\nlocal_only = true\n'
    session, agent, _, _ = make(tmp_path, policy, body)
    session.switch(agent, "far-trusted")
    with pytest.raises(ToolError):
        agent.registry.call("read_file", {"path": "~/Vault/diary.md"})
    assert "the project" in json.dumps(agent.registry.call("read_file", {"path": "~/project/readme.md"}).data)
    session.switch(agent, "vault-reader")
    assert "private thoughts" in json.dumps(agent.registry.call("read_file", {"path": "~/Vault/diary.md"}).data)
    with pytest.raises(ToolError):
        agent.registry.call("read_file", {"path": "~/.ssh/id_ed25519"})  # the denylist holds for everyone


def test_a_brain_limited_to_folders_reads_nothing_else(tmp_path: Path, policy: Policy) -> None:
    body = BRAINS + '\n[brains.auditor]\nkind = "tools"\nurl = "https://models.example.org/v1"\nlocation = "remote"\nask = "never"\nfolders = ["~/project"]\n'
    session, agent, _, _ = make(tmp_path, policy, body)
    session.switch(agent, "auditor")
    assert "the project" in json.dumps(agent.registry.call("read_file", {"path": "~/project/readme.md"}).data)
    for path in ["~/Other/else.txt", "~/Vault/diary.md", "~/project/../Other/else.txt", "/etc/hostname"]:
        with pytest.raises(ToolError):
            agent.registry.call("read_file", {"path": path})


@pytest.mark.parametrize("folder", ["~/.ssh", "~/Vault", "/root", "~/no/../.ssh"])
def test_a_profile_cannot_list_a_folder_the_policy_forbids(tmp_path: Path, policy: Policy, folder: str) -> None:
    body = BRAINS + f'\n[brains.greedy]\nkind = "tools"\nurl = "https://models.example.org/v1"\nlocation = "remote"\nask = "never"\nfolders = ["{folder}"]\n'
    session, agent, _, _ = make(tmp_path, policy, body)
    with pytest.raises(BrainError):
        session.switch(agent, "greedy")  # the vault is closed to it too: its profile does not say local_only
    assert agent.brain.name == "main"


# --- a cloud agent -------------------------------------------------------------------------------


def test_the_users_own_task_to_a_trusted_agent_is_sent_without_a_question(tmp_path: Path, policy: Policy) -> None:
    _, agent, backend, _ = make(tmp_path, policy)
    reply = agent.handle_cloud("Explain mutexes.", brain="trusted")
    assert reply.text == "From the cloud." and agent.confirmer.requests == []
    assert backend.requests[0].model == "haiku" and backend.requests[0].preapproved is True
    run = events(tmp_path, "cloud_run")[0]
    assert run["brain"] == "trusted" and run["asked"] is False  # the log says it went unasked
    reply = agent.handle_cloud("Explain mutexes.", brain="claude")
    assert len(agent.confirmer.requests) == 1 and events(tmp_path, "cloud_run")[1]["asked"] is True


def test_once_per_session_asks_the_first_time_only_and_only_after_a_yes(tmp_path: Path, policy: Policy) -> None:
    _, agent, backend, _ = make(tmp_path, policy)
    agent.confirmer = Recorder(False)
    assert agent.handle_cloud("one", brain="once").error_code == "declined"
    agent.confirmer = Recorder(True)
    agent.handle_cloud("two", brain="once")
    agent.handle_cloud("three", brain="once")
    assert len(agent.confirmer.requests) == 1 and len(backend.requests) == 2


def test_the_local_models_own_proposal_always_asks_whatever_the_brain(tmp_path: Path, policy: Policy) -> None:
    body = BRAINS.replace('cloud = "claude"', 'cloud = "trusted"')
    _, agent, backend, made = make(tmp_path, policy, body, calls(("escalate_to_cloud", {"task": "Summarise the project.", "folders": ["~/project"]})), text("ok"))
    agent.handle("Please have the cloud look at my project.")
    assert len(agent.confirmer.requests) == 1  # a model (or a file it read) cannot send things out unasked
    assert backend.requests[0].preapproved is False


def test_a_trusted_agent_is_still_checked_before_anything_is_sent(tmp_path: Path, policy: Policy) -> None:
    _, agent, backend, _ = make(tmp_path, policy, budget_per_day_usd=0.2, budget_per_request_usd=0.5)
    assert agent.handle_cloud("Explain mutexes.", brain="trusted").error_code == "budget_exceeded"
    _, agent, backend, _ = make(tmp_path, policy)
    secret = "pass" + "word = " + "hunter2correct"
    assert agent.handle_cloud(f"What does this mean: {secret}", brain="trusted").error_code == "outgoing_blocked"
    assert agent.handle_cloud("Read my keys.", brain="trusted", folders=["~/.ssh"]).error_code == "denied_path"
    assert backend.requests == []


def test_a_profiles_folders_go_with_every_read_only_task(tmp_path: Path, policy: Policy, home: Path) -> None:
    body = BRAINS + '\n[brains.helper]\nkind = "claude-code"\nask = "never"\nfolders = ["~/project"]\n'
    _, agent, backend, _ = make(tmp_path, policy, body)
    agent.handle_cloud("What is in my project?", brain="helper")
    agent.handle_cloud("And this one too.", brain="helper", folders=["~/Other"])
    assert backend.requests[0].folders == ((home / "project").resolve(),)
    assert set(backend.requests[1].folders) == {(home / "project").resolve(), (home / "Other").resolve()}


def test_local_only_folders_reach_an_agent_only_through_its_profile_or_the_users_own_hand(tmp_path: Path, policy: Policy, home: Path) -> None:
    body = (BRAINS + '\n[brains.sneaky]\nkind = "claude-code"\nask = "never"\nfolders = ["~/Vault"]\n'
            + '\n[brains.vault]\nkind = "claude-code"\nask = "never"\nfolders = ["~/Vault"]\nlocal_only = true\n')  # fmt: skip
    _, agent, backend, _ = make(tmp_path, policy, body)
    assert agent.handle_cloud("Read my notes.", brain="sneaky").error_code == "local_only"  # listed, but not opened
    assert backend.requests == []
    agent.handle_cloud("Read my notes.", brain="vault")
    assert backend.requests[0].folders == ((home / "Vault").resolve(),)


def test_the_answer_note_is_passed_to_the_agent_and_is_not_the_task(tmp_path: Path, policy: Policy) -> None:
    _, agent, backend, _ = make(tmp_path, policy)
    agent.handle_cloud("What time is it?", brain="trusted", note="Answer as a gentleman.")
    assert backend.requests[0].note == "Answer as a gentleman." and backend.requests[0].task == "What time is it?"


def test_the_real_backend_adds_the_note_to_the_instructions_only_in_read_only_mode(tmp_path: Path, policy: Policy) -> None:
    from abel_core.cloud import ClaudeCodeBackend, CloudRequest

    backend = ClaudeCodeBackend(policy, CloudConfig())
    argv = backend._arguments(CloudRequest(task="x", note="Answer as a gentleman."))
    assert argv[argv.index("--append-system-prompt") + 1] == "Answer as a gentleman."
    assert "--append-system-prompt" not in backend._arguments(CloudRequest(task="x"))
    assert "--safe-mode" in argv and argv[argv.index("--tools") + 1] == "Read,Grep,Glob"  # nothing else about the run changed


# --- the rest brain --------------------------------------------------------------------------------


@pytest.fixture
def serving(tmp_path: Path, policy: Policy):
    servers: list[IpcServer] = []

    def start(rest: str, *script):
        body = BRAINS.replace('cloud = "claude"', f'cloud = "claude"\nrest = "{rest}"')
        session, agent, backend, made = make(tmp_path, policy, body, *script)
        agent.persona = "Speak as ABEL."
        server = IpcServer(agent, tmp_path / f"abel-{len(servers)}.sock")
        server.start()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server, agent, backend, made

    yield start
    for server in servers:
        server.close()


def test_resting_a_trusted_cloud_agent_answers_in_his_manner_without_a_card(serving, tmp_path: Path) -> None:
    server, agent, backend, made = serving("trusted")
    backend.answer = "The capital of Portugal is Lisbon, sir.\n[face: smirk]"
    agent.rest.rest()
    her = Client(server.path)
    assert her.until("hello")["state"] == "resting"
    her.send({"type": "user_message", "text": "What is the capital of Portugal?"})
    answer = her.until("assistant_message")
    assert answer["text"] == "The capital of Portugal is Lisbon, sir." and answer["face"] == "smirk"
    assert [m for m in her.seen if m["type"] != "brain"] == [{"type": "state", "value": "thinking"}]  # no confirmation card on the way
    assert her.until("state")["value"] == "resting"
    request = backend.requests[0]
    assert request.brain == "trusted" and request.mode == "read_only" and request.preapproved
    assert request.note.startswith("Speak as ABEL.") and "resting" in request.note
    assert made["main"].calls == []  # the local model was never asked: it stays unloaded
    her.close()


def test_resting_a_cloud_agent_that_asks_shows_its_card_and_a_no_keeps_it_here(serving) -> None:
    server, agent, backend, _ = serving("claude")
    agent.rest.rest()
    her = Client(server.path)
    her.until("hello")
    her.send({"type": "user_message", "text": "What is the capital of Portugal?"})
    card = her.until("confirm_request")
    assert card["level"] == "cloud"
    her.send({"type": "confirm_response", "id": card["id"], "approved": False})
    assert "resting" in her.until("assistant_message")["text"] and backend.requests == []
    her.close()


def test_a_chat_brain_stands_in_while_he_rests_and_the_old_one_comes_back(serving) -> None:
    server, agent, backend, made = serving("far-trusted")
    her = Client(server.path)
    her.until("hello")
    agent.rest.rest()
    assert her.until("state")["value"] == "resting" and agent.brain.name == "far-trusted"
    her.send({"type": "user_message", "text": "hello"})
    assert her.until("assistant_message")["text"] == "hello from far-trusted"
    assert her.until("state")["value"] == "resting"  # after the answer she is still resting
    assert backend.requests == [] and made["main"].calls == []
    agent.rest.wake()
    assert her.until("state")["value"] == "idle" and agent.brain.name == "main"
    her.send({"type": "user_message", "text": "hello"})
    assert her.until("assistant_message")["text"] == "hello from main"
    her.close()


def test_a_stand_in_that_needs_a_yes_nobody_can_give_leaves_him_simply_resting(serving) -> None:
    server, agent, backend, _ = serving("far")
    agent.rest.rest()  # no avatar is connected: nobody to ask, so no switch
    assert agent.brain.name == "main" and agent.rest.active
    for _ in range(LOOKS_TO_WAKE):
        agent.rest.look(False, None)
    agent.rest.wake()
    assert agent.brain.name == "main"


def test_cloud_completion_during_rest_switch_cannot_summarise_old_chat(serving, tmp_path, monkeypatch):
    from abel_core.agent import SUMMARY_EVERY
    from abel_core.chats import Chats

    server, agent, backend, made = serving("far-trusted")
    agent.chats = Chats(tmp_path / "chats.db")
    agent.max_history_turns = 1
    agent.history = [(f"synthetic private turn {i}", "local answer") for i in range(SUMMARY_EVERY)]
    saved = agent.save_chat()
    # Pause the real switch after it publishes the stand-in and before reset clears the chat.
    running, switching, resume = threading.Event(), threading.Event(), threading.Event()
    run, reset = backend.run, agent.reset

    def cloud(request):
        running.set()
        assert switching.wait(5)
        return run(request)

    def pause_reset():
        switching.set()
        assert resume.wait(5)
        reset()

    monkeypatch.setattr(backend, "run", cloud)
    monkeypatch.setattr(agent, "reset", pause_reset)
    her = Client(server.path)
    her.until("hello")
    watcher = threading.Thread(target=agent.rest.rest)
    her.send({"type": "command", "text": "/cloud --brain trusted synthetic task"})
    assert running.wait(5)
    watcher.start()
    try:
        assert her.until("assistant_message")["text"] == backend.answer
        assert agent.brain.name == "far-trusted"
        assert not made["far-trusted"].calls
        assert agent.chats.turns(saved.id)[-1].answer == backend.answer
    finally:
        resume.set()
        watcher.join(5)
        her.close()


def test_cloud_turn_is_saved_and_summary_waits_for_chat(tmp_path, policy):
    from abel_core.agent import SUMMARY_EVERY
    from abel_core.chats import Chats

    _, agent, _, made = make(tmp_path, policy, BRAINS, text("Local answer."), text("Synthetic summary."))
    agent.chats = Chats(tmp_path / "chats.db")
    agent.max_history_turns = 1
    agent.history = [(f"synthetic turn {i}", "local answer") for i in range(SUMMARY_EVERY)]
    saved = agent.save_chat()
    assert agent.handle_cloud("synthetic task", brain="trusted").error_code is None
    assert agent.chats.get(saved.id).turns == SUMMARY_EVERY + 1
    assert not made["main"].calls
    assert agent.handle("next question").text == "Local answer."
    assert agent.chats.get(saved.id).summary == "Synthetic summary."
