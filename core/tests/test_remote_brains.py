"""Tests for brains on another machine (phase 2c, step 4).

A remote ``tools`` brain works like the local one (the typed tools), but what it is told and what
its tools read is sent to another machine, so the cloud rules apply to data: local-only folders do
not exist for it, secret-shaped text is not sent, and using it needs the user's yes.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from kiri_core.__main__ import main
from kiri_core.audit import AuditLog
from kiri_core.brains import BrainError, Brains
from kiri_core.context import Context
from kiri_core.permissions import Policy
from kiri_core.session import Session
from kiri_core.tools.base import ConfirmRequest, PermissionLevel

from fakes import FakeLLM, calls, text

SECRET = "pass" + "word = " + "hunter2correct"  # assembled: a fake, shaped like a secret

BRAINS = """
[defaults]
chat = "main"

[brains.main]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.homelab]
kind = "tools"
url = "http://192.0.2.5:8080/v1"
location = "remote"

[brains.tunnel]
kind = "tools"
url = "https://models.example.org/v1"
location = "remote"
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / "Vault").mkdir(parents=True)
    (home / "Vault/diary.md").write_text("private thoughts\n")
    (home / "Map").mkdir()
    (home / "Map/SKILL.md").write_text("# map\n")
    (home / "Other").mkdir()
    (home / "plain.txt").write_text("nothing special\n")
    (home / "config.txt").write_text(f"user = me\n{SECRET}\n")
    return home


def make_policy(home: Path, tmp_path: Path, assistant: str) -> Policy:
    cfg = tmp_path / "policy.toml"
    cfg.write_text(f'[local_only]\npaths = ["~/Vault"]\n\n[assistant]\n{assistant}')
    return Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    return make_policy(home, tmp_path, 'system_map = "~/Map"\nnotes_file = "~/Vault/notes.md"\neditable = ["~/Vault", "~/Other"]\n')


class Recorder:
    def __init__(self, answer) -> None:
        self.answer = answer
        self.requests: list[ConfirmRequest] = []

    def confirm(self, request: ConfirmRequest):
        self.requests.append(request)
        return self.answer


def make(tmp_path: Path, policy: Policy, *script, answer=True) -> tuple[Session, object, dict, Recorder]:
    made: dict[str, FakeLLM] = {}

    def llm_for(brain):
        made[brain.name] = FakeLLM(*script) if script else FakeLLM(text(f"hello from {brain.name}"))
        return made[brain.name]

    path = tmp_path / "brains.toml"
    path.write_text(BRAINS)
    s = Session(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"), brains=Brains.load(config_path=path, env={}),
                context=Context(), llm_factory=llm_for)  # fmt: skip
    agent = s.agent()
    recorder = Recorder(answer)
    agent.confirmer = recorder
    return s, agent, made, recorder


# --- the policy a remote brain works under ---------------------------------------------


def test_local_only_folders_do_not_exist_for_an_off_machine_policy(policy, home) -> None:
    remote = policy.off_machine()
    assert policy.is_readable(home / "Vault/diary.md")
    assert not remote.is_readable(home / "Vault/diary.md") and not remote.is_readable(home / "Vault")
    assert remote.is_readable(home / "plain.txt")
    assert remote.local_only_paths == ()


def test_the_off_machine_policy_drops_the_map_and_notes_in_local_only_folders(policy, home) -> None:
    remote = policy.off_machine()
    assert remote.system_map is None  # the map describes this machine: it stays here
    assert remote.notes_file is None
    assert remote.editable_paths == ((home / "Other").resolve(),)


def test_notes_outside_local_only_folders_are_kept(home, tmp_path) -> None:
    remote = make_policy(home, tmp_path, 'notes_file = "~/Other/notes.md"\n').off_machine()
    assert remote.notes_file == (home / "Other/notes.md").resolve()


def test_a_symlink_into_a_local_only_folder_is_no_way_in(policy, home) -> None:
    (home / "shortcut").symlink_to(home / "Vault")
    assert not policy.off_machine().is_readable(home / "shortcut/diary.md")


# --- choosing a remote brain -------------------------------------------------------------


def test_a_remote_brain_is_used_only_after_a_yes_that_says_where_things_go(tmp_path, policy) -> None:
    s, agent, made, recorder = make(tmp_path, policy)
    s.switch(agent, "homelab")
    assert agent.brain.name == "homelab" and agent.off_machine is True
    (request,) = recorder.requests
    assert request.level is PermissionLevel.CLOUD
    details = dict(request.details)
    assert "192.0.2.5" in details["Address"]
    assert "not encrypted" in details["Connection"]
    assert agent.handle("hi").text == "hello from homelab"


def test_an_https_address_is_shown_as_encrypted(tmp_path, policy) -> None:
    s, agent, _, recorder = make(tmp_path, policy)
    s.switch(agent, "tunnel")
    connection = dict(recorder.requests[0].details)["Connection"]
    assert "encrypted" in connection and "not encrypted" not in connection


@pytest.mark.parametrize("answer", [False, None, "yes", 1])
def test_without_a_real_yes_the_brain_stays_as_it_was(tmp_path, policy, answer) -> None:
    s, agent, made, _ = make(tmp_path, policy, answer=answer)
    with pytest.raises(BrainError) as info:
        s.switch(agent, "homelab")
    assert info.value.code == "declined"
    assert agent.brain.name == "main" and agent.off_machine is False and "homelab" not in made


def test_with_nobody_to_ask_a_remote_brain_cannot_be_chosen(tmp_path, policy) -> None:
    s, agent, _, _ = make(tmp_path, policy)
    agent.confirmer = None
    with pytest.raises(BrainError) as info:
        s.switch(agent, "homelab")
    assert info.value.code == "declined" and agent.brain.name == "main"


def test_a_local_brain_needs_no_confirmation(tmp_path, policy) -> None:
    s, agent, _, recorder = make(tmp_path, policy)
    s.switch(agent, "homelab")
    s.switch(agent, "main")
    assert len(recorder.requests) == 1 and agent.off_machine is False


def test_mr_kiri_does_not_start_on_a_remote_brain(tmp_path, policy) -> None:
    path = tmp_path / "brains.toml"
    path.write_text(BRAINS.replace('chat = "main"', 'chat = "homelab"'))
    s = Session(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"), brains=Brains.load(config_path=path, env={}),
                llm_factory=lambda brain: FakeLLM())  # fmt: skip
    with pytest.raises(BrainError) as info:
        s.agent()
    assert info.value.code == "not_available"


# --- what a remote brain can reach -------------------------------------------------------


def tool_reply(llm: FakeLLM) -> dict:
    return json.loads(llm.calls[1]["messages"][-1]["content"])


def test_a_remote_brain_cannot_read_local_only_notes(tmp_path, policy, home) -> None:
    script = (calls(("read_file", {"path": "~/Vault/diary.md"})), text("done"))
    s, agent, made, _ = make(tmp_path, policy, *script)
    s.switch(agent, "homelab")
    agent.handle("read my diary")
    assert tool_reply(made["homelab"])["error_code"] == "denied_path"
    assert "private thoughts" not in made["homelab"].sent()


def test_a_remote_brain_does_not_see_local_only_folders_in_listings(tmp_path, policy, home) -> None:
    script = (calls(("list_dir", {"folder": "~"})), text("done"))
    s, agent, made, _ = make(tmp_path, policy, *script)
    s.switch(agent, "homelab")
    agent.handle("what is in my home folder?")
    sent = made["homelab"].sent()
    assert "plain.txt" in sent and "Vault" not in sent


def test_a_remote_brain_is_not_offered_the_map_or_notes_in_local_only_folders(tmp_path, policy) -> None:
    s, agent, _, _ = make(tmp_path, policy)
    assert {"system_map", "add_note"} <= set(agent.registry.names())
    s.switch(agent, "homelab")
    names = set(agent.registry.names())
    assert "system_map" not in names and "add_note" not in names
    assert "read_file" in names and "write_note" in names  # ~/Other is still editable
    assert agent.models is None  # no model switching on somebody else's server


def test_back_on_the_local_brain_everything_is_there_again(tmp_path, policy) -> None:
    script = (calls(("read_file", {"path": "~/Vault/diary.md"})), text("done"))
    s, agent, made, _ = make(tmp_path, policy, *script)
    s.switch(agent, "homelab")
    s.switch(agent, "main")
    agent.handle("read my diary")
    assert "private thoughts" in made["main"].sent() and "system_map" in agent.registry.names()


# --- secrets do not travel -----------------------------------------------------------------


def test_a_message_with_a_secret_is_not_sent_to_a_remote_brain(tmp_path, policy) -> None:
    s, agent, made, _ = make(tmp_path, policy)
    s.switch(agent, "homelab")
    reply = agent.handle(f"why does this not work: {SECRET}")
    assert reply.error_code == "outgoing_blocked" and made["homelab"].calls == []
    assert SECRET not in reply.text


def test_a_tool_result_with_a_secret_is_withheld_from_a_remote_brain(tmp_path, policy) -> None:
    script = (calls(("read_file", {"path": "~/config.txt"})), text("I could not read it"))
    s, agent, made, _ = make(tmp_path, policy, *script)
    s.switch(agent, "homelab")
    reply = agent.handle("what is in config.txt?")
    assert tool_reply(made["homelab"])["error_code"] == "withheld"
    assert "hunter2correct" not in made["homelab"].sent()
    assert [(a.tool, a.outcome, a.error_code) for a in reply.actions] == [("read_file", "error", "withheld")]
    log = (tmp_path / "audit.jsonl").read_text()
    assert "result_withheld" in log and "hunter2correct" not in log


def test_the_local_brain_still_reads_such_a_file(tmp_path, policy) -> None:
    script = (calls(("read_file", {"path": "~/config.txt"})), text("it has a user line"))
    s, agent, made, _ = make(tmp_path, policy, *script)
    agent.handle("what is in config.txt?")
    assert tool_reply(made["main"])["ok"] is True and "hunter2correct" in made["main"].sent()


def test_the_local_brain_is_sent_a_message_with_a_secret(tmp_path, policy) -> None:
    s, agent, made, _ = make(tmp_path, policy)
    assert agent.handle(f"is this safe to keep in a file? {SECRET}").error_code is None
    assert len(made["main"].calls) == 1


# --- in the terminal ---------------------------------------------------------------------


def test_brain_command_asks_before_a_remote_brain_and_logs_it(tmp_path, policy) -> None:
    s, _, _, _ = make(tmp_path, policy)
    queue = ["/brain homelab", "y", "hi", "/brain tunnel", ""]

    def fake_input(prompt: str = "") -> str:
        if not queue:
            raise EOFError
        return queue.pop(0)

    out = io.StringIO()
    main([], agent_factory=s.agent, input_fn=fake_input, stdout=out, stderr=out)
    shown = out.getvalue()
    assert "192.0.2.5" in shown and "kiri> hello from homelab" in shown
    assert "Now talking to tunnel" not in shown
    events = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    switches = [(e["brain"], e["ok"], e.get("location"), e.get("error")) for e in events if e["event"] == "brain_switch"]
    assert switches == [("homelab", True, "remote", None), ("tunnel", False, None, "declined")]


def test_the_guide_explains_remote_brains() -> None:
    from kiri_core import guide

    brains = guide.topics()["brains"]
    assert "cannot be used yet" not in brains
    assert "local-only" in brains and "confirm" in brains.lower()


@pytest.mark.parametrize("tool, arguments", [("search_text", {"text": "private thoughts", "folder": "~"}),
                                             ("find_files", {"name": "diary", "folder": "~"})])  # fmt: skip
def test_searching_does_not_reach_into_local_only_folders_for_a_remote_brain(tmp_path, policy, tool, arguments) -> None:
    script = (calls((tool, arguments)), text("done"))
    s, agent, made, _ = make(tmp_path, policy, *script)
    agent.llm = FakeLLM(*script)  # the same question to the local brain first: it does find the note
    agent.handle("find it")
    assert "diary.md" in agent.llm.sent()
    s.switch(agent, "homelab")
    agent.handle("find it")
    assert tool_reply(made["homelab"])["ok"] is True and "diary.md" not in made["homelab"].sent()
