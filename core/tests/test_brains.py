"""Tests for brain profiles (phase 2c, step 1): named brains with their own settings and tools."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from kiri_core.__main__ import main
from kiri_core.agent import build_registry
from kiri_core.audit import AuditLog
from kiri_core.brains import TOOL_GROUPS, BrainError, Brains
from kiri_core.context import Context
from kiri_core.permissions import Policy
from kiri_core.session import Session

from fakes import FakeLLM, text


def load(tmp_path: Path, body: str | None, env: dict | None = None) -> Brains:
    path = tmp_path / "brains.toml"
    if body is not None:
        path.write_text(body)
    return Brains.load(config_path=path, env=env or {})


TWO_LOCAL = """
[defaults]
chat = "main"

[brains.main]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.reader]
kind = "tools"
url = "http://localhost:1234/v1"
model = "small-model"
timeout_s = 20
tools = ["files", "system"]
"""


# --- loading -------------------------------------------------------------------------


def test_without_a_file_there_is_one_local_brain_from_the_environment(tmp_path) -> None:
    brains = load(tmp_path, None, {"KIRI_LLM_BASE_URL": "http://127.0.0.1:8080/v1", "KIRI_LLM_MODEL": "m1"})
    assert list(brains.all) == ["local"]
    brain = brains.all["local"]
    assert (brain.kind, brain.location, brain.url, brain.model) == ("tools", "local", "http://127.0.0.1:8080/v1", "m1")
    assert brain.tools == TOOL_GROUPS
    assert brains.chat == "local"


def test_profiles_from_the_file(tmp_path) -> None:
    brains = load(tmp_path, TWO_LOCAL)
    assert list(brains.all) == ["main", "reader"] and brains.chat == "main"
    reader = brains.all["reader"]
    assert (reader.url, reader.model, reader.timeout_s) == ("http://localhost:1234/v1", "small-model", 20.0)
    assert reader.tools == ("files", "system")
    assert brains.all["main"].tools == TOOL_GROUPS  # everything, when not limited


def test_a_claude_code_brain_is_parsed(tmp_path) -> None:
    brains = load(tmp_path, TWO_LOCAL + '\n[brains.strong]\nkind = "claude-code"\nmodel = "opus"\nmodes = ["read_only"]\n')
    strong = brains.all["strong"]
    assert (strong.kind, strong.model, strong.modes) == ("claude-code", "opus", ("read_only",))


def test_a_brain_on_another_machine_must_be_declared_remote(tmp_path) -> None:
    remote = '[brains.homelab]\nkind = "tools"\nurl = "http://192.0.2.5:8080/v1"\n'
    with pytest.raises(BrainError, match="remote"):
        load(tmp_path, TWO_LOCAL + remote)  # defaults to local: not true for that address
    brains = load(tmp_path, TWO_LOCAL + remote + 'location = "remote"\n')
    assert brains.all["homelab"].location == "remote"


@pytest.mark.parametrize(
    "body",
    [
        "not [valid toml",
        '[brains.main]\nkind = "tools"\n',  # no url
        '[brains.main]\nkind = "telepathy"\nurl = "http://127.0.0.1:1/v1"\n',
        '[brains.main]\nkind = "tools"\nurl = "file:///etc/passwd"\n',
        '[brains.main]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\ntools = ["files", "sudo"]\n',
        '[brains.main]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\ntoolz = ["files"]\n',
        '[brains.main]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\nlocation = "moon"\n',
        '[brains."Bad Name"]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\n',
        '[defaults]\nchat = "ghost"\n[brains.main]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\n',
        '[defaults]\nchat = "c"\n[brains.c]\nkind = "claude-code"\n',  # the chat brain must be a tools brain
        '[brains.c]\nkind = "claude-code"\nmodes = ["full"]\n',
        '[brains.main]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\ntimeout_s = 0\n',
        '[extra]\nx = 1\n',
        "[brains]\n",  # a file with no brain at all
    ],
)
def test_bad_files_fail_closed(tmp_path, body: str) -> None:
    with pytest.raises(BrainError):
        load(tmp_path, body)


def test_default_path_follows_xdg(tmp_path, monkeypatch) -> None:
    (tmp_path / "kiri").mkdir()
    (tmp_path / "kiri/brains.toml").write_text(TWO_LOCAL)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert list(Brains.load(env={}).all) == ["main", "reader"]


# --- tool groups ---------------------------------------------------------------------


@pytest.fixture
def policy(tmp_path: Path) -> Policy:
    home = tmp_path / "home"
    home.mkdir()
    return Policy.default(home=home, etc=tmp_path / "etc")


def names(policy: Policy, groups) -> set[str]:
    return set(build_registry(policy, context=Context(), assistant=True, groups=groups).names())


def test_a_brain_is_offered_only_its_tool_groups(policy) -> None:
    assert names(policy, ("files",)) == {"find_files", "search_text", "read_file", "list_dir"}
    assert names(policy, ("files", "git")) >= {"git_status", "git_push", "read_file"}
    assert not any(n.startswith("git_") for n in names(policy, ("files", "system")))
    assert "system_status" in names(policy, ("system",)) and "read_file" not in names(policy, ("system",))


def test_no_groups_given_means_all_as_before(policy) -> None:
    assert names(policy, None) >= {"read_file", "git_status", "system_status"}


# --- a session: switching the brain you talk to ---------------------------------------


def session(tmp_path: Path, policy: Policy, body: str = TWO_LOCAL) -> tuple[Session, dict]:
    made: dict[str, FakeLLM] = {}

    def llm_for(brain):
        made[brain.name] = FakeLLM(text(f"hello from {brain.name}"), text(f"again from {brain.name}"))
        return made[brain.name]

    s = Session(policy=policy, audit=AuditLog(tmp_path / "audit.jsonl"), brains=load(tmp_path, body),
                context=Context(), llm_factory=llm_for)  # fmt: skip
    return s, made


def test_the_session_starts_with_the_default_brain_and_its_tools(tmp_path, policy) -> None:
    s, made = session(tmp_path, policy)
    agent = s.agent()
    assert agent.brain.name == "main"
    assert agent.handle("hi").text == "hello from main"
    assert "git_status" in agent.registry.names()


def test_switching_changes_the_model_and_the_tools(tmp_path, policy) -> None:
    s, made = session(tmp_path, policy)
    agent = s.agent()
    s.switch(agent, "reader")
    assert agent.brain.name == "reader"
    assert agent.handle("hi").text == "hello from reader"
    offered = {t["function"]["name"] for t in made["reader"].calls[0]["tools"]}
    assert "read_file" in offered and "system_status" in offered
    assert not any(n.startswith("git_") or n.startswith("open_") for n in offered)


def test_switching_starts_a_new_conversation(tmp_path, policy) -> None:
    s, made = session(tmp_path, policy)
    agent = s.agent()
    agent.handle("first question")
    s.switch(agent, "reader")
    agent.handle("second question")
    users = [m["content"] for m in made["reader"].calls[0]["messages"] if m["role"] == "user"]
    assert users == ["second question"]  # what one brain was told is not handed to the next


@pytest.mark.parametrize("name, code", [("ghost", "not_found"), ("strong", "not_a_chat_brain"), ("homelab", "not_available")])
def test_brains_that_cannot_be_talked_to(tmp_path, policy, name: str, code: str) -> None:
    body = (TWO_LOCAL + '\n[brains.strong]\nkind = "claude-code"\n'
            '\n[brains.homelab]\nkind = "tools"\nurl = "http://192.0.2.5:8080/v1"\nlocation = "remote"\n')  # fmt: skip
    s, _ = session(tmp_path, policy, body)
    agent = s.agent()
    with pytest.raises(BrainError) as info:
        s.switch(agent, name)
    assert info.value.code == code
    assert agent.brain.name == "main"


# --- /brain in the dev terminal -------------------------------------------------------


def run_cli(s: Session, *lines: str) -> str:
    queue = list(lines)

    def fake_input(prompt: str = "") -> str:
        if not queue:
            raise EOFError
        return queue.pop(0)

    out = io.StringIO()
    main([], agent_factory=s.agent, input_fn=fake_input, stdout=out, stderr=out)
    return out.getvalue()


def test_brain_command_lists_the_brains(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    out = run_cli(s, "/brain")
    main_line = next(line for line in out.splitlines() if "main" in line and "127.0.0.1" in line)
    assert main_line.lstrip().startswith("*")
    assert "reader" in out and "files, system" in out


def test_brain_command_switches_and_logs_it(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    out = run_cli(s, "/brain reader", "hi")
    assert "kiri> hello from reader" in out
    events = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    switch = next(e for e in events if e["event"] == "brain_switch")
    assert (switch["brain"], switch["ok"]) == ("reader", True)


def test_brain_command_with_an_unknown_name(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    out = run_cli(s, "/brain ghost", "hi")
    assert "main" in out and "reader" in out  # it says which brains exist
    assert "kiri> hello from main" in out


def test_help_lists_the_brain_command(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    assert "/brain" in run_cli(s, "/help")
