"""Tests for brain profiles (phase 2c, step 1): named brains with their own settings and tools."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from abel_core.__main__ import main
from abel_core.agent import build_registry
from abel_core.audit import AuditLog
from abel_core.brains import TOOL_GROUPS, BrainError, Brains
from abel_core.context import Context
from abel_core.permissions import Policy
from abel_core.session import Session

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
    brains = load(tmp_path, None, {"ABEL_LLM_BASE_URL": "http://127.0.0.1:8080/v1", "ABEL_LLM_MODEL": "m1"})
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
        '[brains.c]\nkind = "claude-code"\nmodes = ["everything"]\n',
        '[brains.main]\nkind = "tools"\nurl = "http://127.0.0.1:1/v1"\ntimeout_s = 0\n',
        '[extra]\nx = 1\n',
        "[brains]\n",  # a file with no brain at all
    ],
)
def test_bad_files_fail_closed(tmp_path, body: str) -> None:
    with pytest.raises(BrainError):
        load(tmp_path, body)


def test_default_path_follows_xdg(tmp_path, monkeypatch) -> None:
    (tmp_path / "abel").mkdir()
    (tmp_path / "abel/brains.toml").write_text(TWO_LOCAL)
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


@pytest.mark.parametrize("name, code", [("ghost", "not_found"), ("strong", "not_a_chat_brain"), ("homelab", "declined")])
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
    assert "abel> hello from reader" in out
    events = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    switch = next(e for e in events if e["event"] == "brain_switch")
    assert (switch["brain"], switch["ok"]) == ("reader", True)


def test_brain_command_with_an_unknown_name(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    out = run_cli(s, "/brain ghost", "hi")
    assert "main" in out and "reader" in out  # it says which brains exist
    assert "abel> hello from main" in out


def test_help_lists_the_brain_command(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    assert "/brain" in run_cli(s, "/help")


# --- adding a brain (phase 2c, step 3) -------------------------------------------------

from abel_core.brains import prepare_brain, write_brains  # noqa: E402

WITH_COMMENT = "# my own comment\n" + TWO_LOCAL


def test_a_new_brain_is_appended_and_the_rest_of_the_file_is_kept(tmp_path) -> None:
    brains = load(tmp_path, WITH_COMMENT)
    text, block, new = prepare_brain(brains, "qwen", {"kind": "tools", "url": "http://localhost:1234/v1",
                                                      "tools": ["files"]})  # fmt: skip
    assert text.startswith(WITH_COMMENT.rstrip()) and block in text and "[brains.qwen]" in block
    assert new.all["qwen"].tools == ("files",)
    write_brains(brains.path, text)
    assert list(load(tmp_path, None).all) == ["main", "reader", "qwen"]
    assert (tmp_path / "brains.toml").stat().st_mode & 0o777 == 0o600
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("brains")] == ["brains.toml"]  # no temp left


def test_without_a_file_the_current_brain_is_written_too(tmp_path) -> None:
    brains = load(tmp_path, None, {"ABEL_LLM_BASE_URL": "http://127.0.0.1:8080/v1", "ABEL_LLM_MODEL": "m1"})
    text, _, new = prepare_brain(brains, "claude", {"kind": "claude-code", "model": "sonnet", "budget_per_request": 0.5})
    assert not (tmp_path / "brains.toml").exists()  # preparing writes nothing
    write_brains(brains.path, text)
    again = load(tmp_path, None)
    assert list(again.all) == ["local", "claude"] and again.chat == "local" and again.cloud == "claude"
    assert (again.all["local"].url, again.all["local"].model) == ("http://127.0.0.1:8080/v1", "m1")
    assert again.all["claude"].budget_per_request == 0.5


@pytest.mark.parametrize(
    "name, settings, code",
    [
        ("main", {"kind": "tools", "url": "http://127.0.0.1:1/v1"}, "exists"),
        ("add", {"kind": "tools", "url": "http://127.0.0.1:1/v1"}, "bad_config"),  # reserved: /brain add
        ("Bad Name", {"kind": "tools", "url": "http://127.0.0.1:1/v1"}, "bad_config"),
        ("x", {"kind": "tools", "url": "http://192.0.2.5:1/v1"}, "bad_config"),  # remote, not declared
        ("x", {"kind": "tools", "url": "http://127.0.0.1:1/v1", "tools": ["sudo"]}, "bad_config"),
        ("x", {"kind": "tools", "url": 'http://127.0.0.1:1/v1"\n[brains.evil]\nkind = "claude-code'}, "bad_config"),
        ("x", {"kind": "tools", "url": "http://127.0.0.1:1/v1 x"}, "bad_config"),
        ("x", {"kind": "claude-code", "model": 'opus"\nmodes = ["workspace"]\nx = "'}, "bad_config"),
        ("x", {"kind": "claude-code", "budget_per_request": -1.0}, "bad_config"),
        ("x]\n[brains.evil", {"kind": "claude-code"}, "bad_config"),
        ('x]\nkind = "claude-code"\n[brains.evil', {"kind": "claude-code"}, "bad_config"),
    ],
)
def test_a_bad_new_brain_is_refused(tmp_path, name: str, settings: dict, code: str) -> None:
    brains = load(tmp_path, TWO_LOCAL)
    with pytest.raises(BrainError) as info:
        prepare_brain(brains, name, settings)
    assert info.value.code == code


def test_brains_built_in_code_cannot_be_added_to(tmp_path) -> None:
    brains = Brains(dict(load(tmp_path, TWO_LOCAL).all), chat="main")  # no file behind it
    with pytest.raises(BrainError) as info:
        prepare_brain(brains, "x", {"kind": "claude-code"})
    assert info.value.code == "not_available"


def test_brain_add_asks_the_questions_and_writes_after_a_yes(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    out = run_cli(s, "/brain add", "qwen", "1", "http://localhost:1234/v1", "small", "", "files, system", "25", "y",
                  "/brain", "/brain qwen", "hi")  # fmt: skip
    assert "[brains.qwen]" in out  # shown before asking
    assert "abel> hello from qwen" in out
    qwen = load(tmp_path, None).all["qwen"]
    assert (qwen.url, qwen.model, qwen.tools, qwen.timeout_s) == ("http://localhost:1234/v1", "small", ("files", "system"), 25.0)
    events = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    added = next(e for e in events if e["event"] == "brain_add")
    assert (added["brain"], added["kind"], added["ok"]) == ("qwen", "tools", True)


def test_brain_add_with_enter_for_the_optional_answers(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    run_cli(s, "/brain add fast", "", "http://127.0.0.1:9000/v1", "", "", "", "", "yes")
    fast = load(tmp_path, None).all["fast"]
    assert (fast.kind, fast.model, fast.tools, fast.timeout_s) == ("tools", None, TOOL_GROUPS, None)


def test_brain_add_a_cloud_agent(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    out = run_cli(s, "/brain add", "strong", "2", "opus", "read-only", "1.5", "600", "y", "/brain")
    strong = load(tmp_path, None).all["strong"]
    assert (strong.kind, strong.model, strong.modes, strong.budget_per_request, strong.timeout_s) == (
        "claude-code", "opus", ("read_only",), 1.5, 600.0)  # fmt: skip
    assert "/cloud --brain strong" in out


def test_brain_add_marks_another_machine_as_remote_and_says_so(tmp_path, policy) -> None:
    s, _ = session(tmp_path, policy)
    out = run_cli(s, "/brain add", "homelab", "1", "http://192.0.2.5:8080/v1", "", "", "", "", "y")
    assert load(tmp_path, None).all["homelab"].location == "remote"
    assert "another machine" in out


@pytest.mark.parametrize(
    "answers",
    [
        ("qwen", "1", "http://localhost:1234/v1", "", "", "", "", "n"),  # said no
        ("qwen", "1", "http://localhost:1234/v1", "", "", "", "", ""),  # Enter is no
        ("qwen", "1", "http://localhost:1234/v1"),  # the input ended half-way
        ("",),  # no name
        ("main",),  # exists already
        ("qwen", "3"),  # not a kind
        ("qwen", "1", "ftp://x/v1", "", "", "", "", "y"),
        ("qwen", "1", "http://localhost:1234/v1", "", "", "files, sudo", "", "y"),
        ("qwen", "1", "http://localhost:1234/v1", "", "", "", "soon", "y"),
        ("qwen", "2", "opus", "", "lots", "", "y"),
    ],
)
def test_brain_add_writes_nothing_unless_everything_is_right_and_confirmed(tmp_path, policy, answers) -> None:
    s, _ = session(tmp_path, policy)
    before = (tmp_path / "brains.toml").read_text()
    out = run_cli(s, "/brain add", *answers)
    assert (tmp_path / "brains.toml").read_text() == before
    assert "nothing was written" in out.lower()


def test_help_and_guide_explain_brain_add() -> None:
    from abel_core import guide
    from abel_core.__main__ import HELP

    assert "/brain add" in HELP and "/brain add" in guide.topics()["brains"]


@pytest.mark.parametrize("value", ['plain', 'a "quoted" word', 'two\nlines = "x"', "back\\slash", "tab\there", "ünïcode"])
def test_text_is_written_so_that_it_reads_back_as_the_same_text(value: str) -> None:
    import tomllib

    from abel_core.brains import _block

    assert tomllib.loads(_block("x", {"kind": value}))["brains"]["x"] == {"kind": value}


@pytest.mark.parametrize(
    "url, local",
    [
        ("http://127.0.0.1:8080/v1", True),
        ("http://127.0.0.2/v1", True),
        ("http://localhost:1234/v1", True),
        ("http://LOCALHOST:1234/v1", True),
        ("http://[::1]:8080/v1", True),
        ("http://127.example.org/v1", False),  # a name, not an address
        ("http://127.0.0.1.example.org/v1", False),
        ("http://localhost.example.org/v1", False),
        ("http://192.0.2.5/v1", False),
        ("http://0.0.0.0:8080/v1", False),
        ("http://user@example.org/v1", False),
        ("http://127.0.0.1@example.org/v1", False),
        ("http:///v1", False),
    ],
)
def test_what_counts_as_this_machine(url: str, local: bool) -> None:
    from abel_core.brains import is_this_machine

    assert is_this_machine(url) is local


def test_local_request_cannot_follow_a_switch_but_new_requests_can(tmp_path, policy):
    from abel_core.llm import LLMUnavailableError
    from abel_core.local_request import LocalRequest

    s, made = session(tmp_path, policy, TWO_LOCAL + '\n[brains.away]\nkind = "tools"\nurl = "https://provider.invalid/v1"\nlocation = "remote"\n')
    agent = s.agent()
    pending = LocalRequest.capture(agent)
    s.switch(agent, "away", asked=True)
    with pytest.raises(LLMUnavailableError, match="local"):
        pending.chat([{"role": "user", "content": "synthetic private data"}])
    assert not made["away"].calls
    assert agent.handle("new question").text == "hello from away"
    assert "synthetic private data" not in made["away"].sent()
