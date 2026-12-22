"""Tests for Codex as a second cloud agent: how it is called, how it is shut in, how its output is read."""

from __future__ import annotations

import dataclasses
import json
import tomllib
from pathlib import Path

import pytest
from adapter_lab import adapter, peer  # noqa: F401

from abel_core import codex
from abel_core.audit import AuditLog
from abel_core.brains import BrainError, Brains
from abel_core.cloud import CloudConfig, CloudRequest, CloudService
from abel_core.codex import CodexBackend, parse_events
from abel_core.permissions import Policy
from abel_core.tools import ToolError

from test_cloud import Fake, fails_after  # the fake command-line program and its recorder

THREAD = "01a22975-0382-7820-9d23-31ab1855c381"
EVENTS = [
    {"type": "thread.started", "thread_id": THREAD},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": "I will look."}},
    {"type": "item.completed", "item": {"id": "item_1", "type": "command_execution", "command": "cat a", "aggregated_output": "x", "exit_code": 0, "status": "completed"}},
    {"type": "item.completed", "item": {"id": "item_2", "type": "agent_message", "text": "The answer is 42."}},
    {"type": "turn.completed", "usage": {"input_tokens": 2300, "cached_input_tokens": 2000, "output_tokens": 57, "reasoning_output_tokens": 0}},
]  # fmt: skip


def stream(events: list) -> str:
    return "\n".join(json.dumps(e) for e in events) + "\n"


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    for folder in [".ssh", ".codex", "project/src", "project/deep/a/b/c/d/e/f", "project/.git", "vault/diary", "ws"]:
        (home / folder).mkdir(parents=True)
    (tmp_path / "etc").mkdir()
    (home / "project/src/main.py").write_text("print('hi')\n")
    return home


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    return Policy.default(home=home, etc=tmp_path / "etc")


def backend(policy: Policy, tmp_path: Path, fake: Fake, **config) -> CodexBackend:
    return CodexBackend(policy, CloudConfig(**config), binary=fake.path, state_dir=tmp_path / "state")


def rules(args: list[str]) -> dict:
    """The file rules a run was given, parsed the way Codex would: as TOML."""
    value = next(a for a in args if a.startswith("permissions.abel.filesystem="))
    return tomllib.loads("t = " + value.split("=", 1)[1])["t"]


def run(policy, tmp_path, request: CloudRequest, **config):
    fake = Fake(tmp_path, stream(EVENTS))
    result = backend(policy, tmp_path, fake, **config).run(request)
    return fake, result


# --- how Codex is called -----------------------------------------------------------------------------


def test_a_run_is_unattended_isolated_and_gets_the_task_on_stdin(policy, tmp_path, home) -> None:
    fake, result = run(policy, tmp_path, CloudRequest(task="explain --this; rm -rf ~"))
    args = fake.args
    assert args[0] == "exec" and args[-1] == "-" and fake.stdin == "explain --this; rm -rf ~"
    assert "explain --this; rm -rf ~" not in args  # the task is never an argument
    for flag in ["--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"]:
        assert flag in args
    settings = [args[i + 1] for i, a in enumerate(args) if a == "-c"]
    assert "project_doc_max_bytes=0" in settings  # no AGENTS.md is picked up
    assert 'web_search="disabled"' in settings and "skills.bundled.enabled=false" in settings
    assert 'default_permissions="abel"' in settings and "permissions.abel.network.enabled=false" in settings
    off = [args[i + 1] for i, a in enumerate(args) if a == "--disable"]
    assert set(off) == set(codex.SWITCHED_OFF) and {"hooks", "apps", "plugins", "memories"} <= set(off)
    assert result.ok and result.text == "The answer is 42." and result.session_id == THREAD


@pytest.mark.parametrize("flag", ["--sandbox", "-s", "--dangerously-bypass-approvals-and-sandbox", "--approve-for-me",
                                  "--add-dir", "--trust", "--dangerously-bypass-hook-trust", "--enable", "--oss"])  # fmt: skip
def test_a_run_never_uses_the_weaker_or_wider_options(policy, tmp_path, home, flag) -> None:
    # "--sandbox" matters most: with it Codex ignores the permission profile, and its read-only sandbox reads the whole disk.
    for request in [CloudRequest(task="t"), CloudRequest(task="t", folders=(home / "project",)), CloudRequest(task="t", mode="workspace")]:
        fake, _ = run(policy, tmp_path, request, workspace=home / "ws")
        assert flag not in fake.args


def test_it_runs_in_a_private_empty_folder_with_a_bare_environment(policy, tmp_path, home, monkeypatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-key")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/run/user/1000/agent")
    fake, _ = run(policy, tmp_path, CloudRequest(task="t"))
    assert fake.cwd == tmp_path / "state" / "codex-cwd" and list(fake.cwd.iterdir()) == []
    assert (fake.cwd.stat().st_mode & 0o777) == 0o700
    assert fake.value_after("-C") == str(fake.cwd)
    assert set(fake.env) <= {"HOME", "PATH", "LANG", "PWD", "SHLVL", "_", "OLDPWD"}
    assert fake.env["HOME"] == str(home)


def test_model_and_an_earlier_conversation_are_passed_on(policy, tmp_path) -> None:
    fake, _ = run(policy, tmp_path, CloudRequest(task="and then?", model="gpt-5.5-codex", resume=THREAD))
    args = fake.args
    assert fake.value_after("-m") == "gpt-5.5-codex"
    assert args[-3:] == ["resume", THREAD, "-"]
    assert args.index("-C") < args.index("resume")  # the folder and the rules come before "resume", or Codex ignores them
    assert max(i for i, a in enumerate(args) if a == "-c") < args.index("resume")


@pytest.mark.parametrize("request_", [
    CloudRequest(task="t", model="--oss"), CloudRequest(task="t", model="a b"), CloudRequest(task="t", resume="--last"),
    CloudRequest(task="t", resume="../x"), CloudRequest(task="t", mode="full"), CloudRequest(task="t", mode="anything"),
])  # fmt: skip
def test_a_bad_request_is_refused_before_anything_starts(policy, tmp_path, request_) -> None:
    fake = Fake(tmp_path, stream(EVENTS))
    with pytest.raises(ToolError):
        backend(policy, tmp_path, fake).run(request_)
    assert not fake.log.exists() and not (tmp_path / "state").exists()


def test_a_note_on_how_to_answer_goes_before_the_task(policy, tmp_path) -> None:
    fake, _ = run(policy, tmp_path, CloudRequest(task="what time is it?", note="Answer briefly."))
    assert fake.stdin == "Answer briefly.\n\n---\n\nwhat time is it?"


# --- the file rules: everything closed, then what is shared --------------------------------------------


def test_read_only_closes_the_disk_and_opens_only_what_was_shared(policy, tmp_path, home) -> None:
    fake, _ = run(policy, tmp_path, CloudRequest(task="t", folders=(home / "project",)))
    table = rules(fake.args)
    assert table[":root"] == "deny" and table[":minimal"] == "read"
    assert table[":tmpdir"] == "deny" and table[":slash_tmp"] == "deny"
    assert table[str(home / "project")] == "read" and table[str(fake.cwd)] == "read"
    assert "write" not in table.values()
    opened = [k for k, v in table.items() if v == "read" and not k.startswith(":")]
    assert sorted(opened) == sorted([str(home / "project"), str(fake.cwd)])  # the fake program is outside the home folder
    assert str(home) not in table and table["glob_scan_max_depth"] == codex.GLOB_DEPTH


def test_private_files_inside_a_shared_folder_are_closed_by_exact_path(policy, tmp_path, home) -> None:
    project = home / "project"
    private = [project / ".env", project / ".ENV", project / "deep/a/b/c/d/e/f/.env.local", project / "src/server.PEM",
               project / "src/id_rsa.pub", project / ".git/.netrc", project / "deep/.ssh"]  # fmt: skip
    for path in private[:-1]:
        path.write_text("private\n")
    (private[-1]).mkdir()
    (private[-1] / "config").write_text("private\n")
    fake, _ = run(policy, tmp_path, CloudRequest(task="t", folders=(project,)))
    table = rules(fake.args)
    for path in private:
        assert table[str(path)] == "deny", path  # upper case, deep down, a whole folder: each by its own path
    assert str(private[-1] / "config") not in table  # the folder is closed whole
    assert str(project / "src/main.py") not in table
    assert table[f"{project}/**/.env"] == "deny" and table[f"{project}/**/*.pem"] == "deny"  # second layer: appears later


def test_denied_and_unshared_local_only_folders_inside_what_is_shared_are_closed(home, tmp_path) -> None:
    base = Policy.default(home=home, etc=tmp_path / "etc")
    policy = dataclasses.replace(base, deny_paths=base.deny_paths + (home / "project/src",), local_only_paths=(home / "ws/notes",))
    (home / "ws/notes").mkdir()
    fake, _ = run(policy, tmp_path, CloudRequest(task="t", folders=(home / "project",), shielded=(home / "project/deep",)))
    table = rules(fake.args)
    assert table[str(home / "project/src")] == "deny" and table[str(home / "project/deep")] == "deny"
    assert str(home / "ws/notes") not in table  # outside what is shared: the root rule already closes it
    fake, _ = run(policy, tmp_path, CloudRequest(task="t", mode="workspace", local_only=True), workspace=home / "ws")
    assert rules(fake.args)[str(home / "ws/notes")] == "deny"  # a local-only folder is never writable ground


def test_a_shielded_folder_is_closed(policy, tmp_path, home) -> None:
    fake, _ = run(policy, tmp_path, CloudRequest(task="t", folders=(home / "project",), shielded=(home / "project/deep",)))
    assert rules(fake.args)[str(home / "project/deep")] == "deny"


def test_links_are_not_followed_into_private_places(policy, tmp_path, home) -> None:
    (home / ".ssh/id_ed25519").write_text("private\n")
    (home / "project/keys").symlink_to(home / ".ssh")
    (home / "project/loop").symlink_to(home / "project")
    with fails_after(10):
        fake, _ = run(policy, tmp_path, CloudRequest(task="t", folders=(home / "project",)))
    table = rules(fake.args)
    assert not any(k.startswith(str(home / ".ssh")) and v != "deny" for k, v in table.items())
    assert str(home / ".ssh") not in [k for k, v in table.items() if v == "read"]  # what the link points at stays closed (the root rule)


@pytest.mark.parametrize("name", ["we*ird", "what?", "a[1]", "x{y}", "new\nline", "bell\x07"])
def test_a_name_that_would_be_read_as_a_pattern_is_refused(policy, tmp_path, home, name) -> None:
    odd = home / name
    odd.mkdir()
    fake = Fake(tmp_path, stream(EVENTS))
    with pytest.raises(ToolError) as shared:
        backend(policy, tmp_path, fake).run(CloudRequest(task="t", folders=(odd,)))
    assert shared.value.code == "cannot_protect"
    (home / "project" / f"{name}.pem").write_text("private\n")  # a private file whose own name cannot be written as a rule
    with pytest.raises(ToolError) as inside:
        backend(policy, tmp_path, fake).run(CloudRequest(task="t", folders=(home / "project",)))
    assert inside.value.code == "cannot_protect" and not fake.log.exists()


def test_too_much_to_check_is_refused_not_skipped(policy, tmp_path, home, monkeypatch) -> None:
    for n in range(30):
        (home / "project" / f"f{n}.txt").write_text("x")
    fake = Fake(tmp_path, stream(EVENTS))
    monkeypatch.setattr(codex, "MAX_SCAN_ENTRIES", 20)
    with pytest.raises(ToolError) as too_many:
        backend(policy, tmp_path, fake).run(CloudRequest(task="t", folders=(home / "project",)))
    monkeypatch.setattr(codex, "MAX_SCAN_ENTRIES", 200_000)
    for n in range(12):
        (home / "project" / f"k{n}.pem").write_text("private\n")
    monkeypatch.setattr(codex, "MAX_PRIVATE", 10)
    with pytest.raises(ToolError) as too_private:
        backend(policy, tmp_path, fake).run(CloudRequest(task="t", folders=(home / "project",)))
    monkeypatch.setattr(codex, "MAX_PRIVATE", 600)
    monkeypatch.setattr(codex, "MAX_TABLE_BYTES", 500)
    with pytest.raises(ToolError) as too_long:
        backend(policy, tmp_path, fake).run(CloudRequest(task="t", folders=(home / "project",)))
    monkeypatch.setattr(codex, "MAX_TABLE_BYTES", 100_000)
    monkeypatch.setattr(codex, "MAX_SCAN_SECONDS", -1.0)
    with pytest.raises(ToolError) as too_slow:
        backend(policy, tmp_path, fake).run(CloudRequest(task="t", folders=(home / "project",)))
    assert {e.value.code for e in (too_many, too_private, too_long, too_slow)} == {"cannot_protect"}
    assert not fake.log.exists()


def test_the_rules_survive_awkward_but_legal_names(policy, tmp_path, home) -> None:
    odd = home / 'My Odd "quoted" \\ back é ünï = , #'
    odd.mkdir()
    (odd / ".env").write_text("private\n")
    fake, _ = run(policy, tmp_path, CloudRequest(task="t", folders=(odd,)))
    table = rules(fake.args)  # parses as TOML, and the keys are the very paths
    assert table[str(odd)] == "read" and table[str(odd / ".env")] == "deny"


def test_workspace_mode_opens_only_the_workspace_for_writing(policy, tmp_path, home) -> None:
    (home / "ws/.env").write_text("private\n")
    fake, _ = run(policy, tmp_path, CloudRequest(task="build it", mode="workspace"), workspace=home / "ws")
    table = rules(fake.args)
    assert fake.cwd == home / "ws" and table[str(home / "ws")] == "write" and table[":root"] == "deny"
    assert [k for k, v in table.items() if v == "write"] == [str(home / "ws")]
    assert table[str(home / "ws/.env")] == "deny"
    assert "permissions.abel.network.enabled=false" in fake.args  # no network in workspace mode either
    with pytest.raises(ToolError):
        backend(policy, tmp_path, fake, workspace=home / "ws").run(CloudRequest(task="t", mode="workspace", folders=(home / "project",)))
    for bad in [None, home, home / ".ssh", tmp_path / "elsewhere"]:
        with pytest.raises(ToolError) as refused:
            backend(policy, tmp_path, fake, workspace=bad).run(CloudRequest(task="t", mode="workspace"))
        assert refused.value.code == "bad_workspace"


def test_its_own_program_folder_is_opened_only_when_it_is_a_folder_of_its_own(policy, tmp_path, home) -> None:
    release = home / ".codex/packages/standalone/releases/1.0"
    (release / "bin").mkdir(parents=True)
    fake = Fake(tmp_path, stream(EVENTS))
    real = release / "bin/codex"
    real.write_text(fake.path.read_text())
    real.chmod(0o755)
    (home / ".local/bin").mkdir(parents=True)
    (home / ".local/bin/codex").symlink_to(real)
    b = CodexBackend(policy, CloudConfig(), binary=home / ".local/bin/codex", state_dir=tmp_path / "state")
    b.run(CloudRequest(task="t"))
    table = rules(fake.args)
    assert table[str(release)] == "read"
    assert str(home / ".codex") not in table and str(home / ".local") not in table and str(home / ".local/bin") not in table
    assert b._program_folder(str(home / ".local/bin/codex")) == release
    plain = home / ".local/bin/other-codex"
    plain.write_text("#!/bin/sh\n")
    assert b._program_folder(str(plain)) is None  # ~/.local would be opened: never
    assert b._program_folder("/usr/bin/true") is None  # a system install needs nothing opened


def test_without_the_program_or_the_sandbox_tool_nothing_runs(policy, tmp_path, monkeypatch) -> None:
    missing = CodexBackend(policy, CloudConfig(), binary=tmp_path / "no-codex", state_dir=tmp_path / "state")
    result = missing.run(CloudRequest(task="t"))
    assert (result.ok, result.error_code) == (False, "unavailable") and "not installed" in result.text
    monkeypatch.setattr(codex, "sandbox_ready", lambda: False)
    fake = Fake(tmp_path, stream(EVENTS))
    with pytest.raises(ToolError) as refused:
        backend(policy, tmp_path, fake).run(CloudRequest(task="t"))
    assert refused.value.code == "sandbox_unavailable" and not fake.log.exists()


def test_a_run_that_takes_too_long_is_ended_with_its_children(policy, tmp_path) -> None:
    fake = Fake(tmp_path, stream(EVENTS), sleep=30)
    with fails_after(10):
        result = backend(policy, tmp_path, fake, timeout_s=1).run(CloudRequest(task="t"))
    assert (result.ok, result.error_code) == (False, "timeout")


# --- reading what it says ------------------------------------------------------------------------------


def test_the_answer_is_the_last_message_of_a_completed_turn() -> None:
    result = parse_events(stream(EVENTS).encode(), CloudRequest(task="t", model="m1"), 1234)
    assert (result.ok, result.text, result.session_id, result.turns) == (True, "The answer is 42.", THREAD, 1)
    assert (result.tokens_in, result.tokens_out, result.cost_usd, result.duration_ms, result.model) == (2300, 57, 0.0, 1234, "m1")


@pytest.mark.parametrize(("events", "code", "says"), [
    (EVENTS[:5], "cloud_error", "without an answer"),  # the turn never completed
    (EVENTS[:2] + EVENTS[5:], "cloud_error", "without an answer"),  # completed, but said nothing
    (EVENTS[:2] + [{"type": "turn.failed", "error": {"message": "usage limit reached"}}], "cloud_error", "usage limit reached"),
    (EVENTS + [{"type": "error", "message": "stream  dropped\n\x1b[31m"}], "cloud_error", "stream dropped"),
    ([{"type": "turn.failed", "error": "not a table"}], "cloud_error", "Codex reported an error"),
    ([{"type": "error", "message": "x" * 5000}], "cloud_error", "x" * 300),
])  # fmt: skip
def test_anything_but_a_finished_answer_is_an_error(events, code, says) -> None:
    result = parse_events(stream(events).encode(), CloudRequest(task="t"))
    assert (result.ok, result.error_code) == (False, code) and says in result.text and len(result.text) <= 300


@pytest.mark.parametrize("raw", [b"", b"\n\n", b"not json\n", b'["a list"]\n', b'{"type": "thread.started"}\nnot json\n', b"\xff\xfe{", b"5\n"])
def test_output_that_is_not_an_event_stream_is_not_guessed_at(raw) -> None:
    result = parse_events(raw, CloudRequest(task="t"))
    assert (result.ok, result.error_code) == (False, "bad_output")


def test_odd_values_in_the_stream_do_no_harm(monkeypatch) -> None:
    events = [
        {"type": "thread.started", "thread_id": "../../etc/passwd"}, {"type": "thread.started", "thread_id": 7},
        {"type": "item.completed", "item": "text"}, {"type": "item.completed", "item": {"type": "agent_message", "text": ["x"]}},
        {"type": "item.completed", "item": {"type": "command_execution", "status": "declined"}},
        {"type": "item.completed", "item": {"type": "agent_message", "text": "fine"}},
        {"type": "turn.completed", "usage": {"input_tokens": "many", "output_tokens": -5}}, {"type": "turn.completed", "usage": "none"},
        {"type": "turn.completed", "usage": {"input_tokens": True, "output_tokens": 9}}, {"type": 12}, {},
    ]  # fmt: skip
    result = parse_events(stream(events).encode(), CloudRequest(task="t"))
    assert result.ok and result.text == "fine" and result.session_id is None  # an id that is not an id is not kept
    assert (result.denials, result.turns, result.tokens_in, result.tokens_out) == (1, 3, None, 9)
    monkeypatch.setattr(codex, "MAX_OUTPUT_BYTES", 100)
    assert parse_events(stream(EVENTS).encode(), CloudRequest(task="t")).error_code == "bad_output"


# --- as a brain ----------------------------------------------------------------------------------------


def brains_file(tmp_path: Path, text: str) -> Brains:
    path = tmp_path / "brains.toml"
    path.write_text('[brains.local]\nkind = "tools"\nurl = "http://127.0.0.1:8080/v1"\n\n' + text)
    return Brains.load(config_path=path, env={})


def test_a_codex_brain_has_its_own_kind_modes_and_no_full_mode(tmp_path) -> None:
    brains = brains_file(tmp_path, '[brains.codex]\nkind = "codex"\nmodel = "gpt-5.5-codex"\nask = "session"\n')
    brain = brains.all["codex"]
    assert (brain.kind, brain.location, brain.modes, brain.ask) == ("codex", "remote", ("read_only", "workspace"), "session")
    assert brains.cloud == "codex"  # the only cloud agent there is: the default one
    for bad in ['modes = ["full"]', 'modes = ["read_only", "full"]', "budget_per_request = 1.0", 'url = "https://x.example/v1"', 'key = "k"', 'tools = ["files"]']:
        with pytest.raises(BrainError):
            brains_file(tmp_path, f'[brains.codex]\nkind = "codex"\n{bad}\n')


class Recorder:
    def __init__(self, name: str, modes=("read_only", "workspace", "full"), priced: bool = True) -> None:
        self.name, self.modes, self.priced, self.requests = name, modes, priced, []

    def run(self, request: CloudRequest):
        from abel_core.cloud import CloudResult

        self.requests.append(request)
        return CloudResult("done", True, session_id=THREAD, tokens_in=10, tokens_out=2)


def service(tmp_path, policy, home, text: str, **config):
    claude, cdx = Recorder("claude-code"), Recorder("codex", modes=("read_only", "workspace"), priced=False)
    audit = AuditLog(tmp_path / "audit.jsonl")
    cloud = CloudService(policy, CloudConfig(workspace=home / "ws", **config), claude, audit, brains=brains_file(tmp_path, text), others=(cdx,))
    return cloud, claude, cdx, audit


BOTH = '[brains.claude]\nkind = "claude-code"\nmodes = ["read_only", "workspace", "full"]\n\n[brains.codex]\nkind = "codex"\n'


def test_the_kind_of_a_brain_picks_the_program_that_runs_it(tmp_path, policy, home) -> None:
    cloud, claude, cdx, audit = service(tmp_path, policy, home, BOTH)
    cloud.execute(cloud.prepare("one", brain="codex", by_user=True))
    cloud.execute(cloud.prepare("two", brain="claude", by_user=True))
    cloud.execute(cloud.prepare("three", by_user=True))  # no brain named: the default one (the first cloud agent)
    assert [r.task for r in cdx.requests] == ["one"] and [r.task for r in claude.requests] == ["two", "three"]
    runs = [e for e in audit.read() if e["event"] == "cloud_run"]
    assert [(e["backend"], e["brain"]) for e in runs] == [("codex", "codex"), ("claude-code", "claude"), ("claude-code", "claude")]
    assert runs[0]["tokens_in"] == 10 and runs[0]["tokens_out"] == 2 and runs[0]["cost_usd"] == 0.0


def test_each_brain_keeps_its_own_conversation(tmp_path, policy, home) -> None:
    cloud, claude, cdx, _ = service(tmp_path, policy, home, BOTH)
    cloud.execute(cloud.prepare("one", brain="codex", by_user=True))
    assert cloud.prepare("more", brain="codex", by_user=True).resume == THREAD
    assert cloud.prepare("other", brain="claude", by_user=True).resume is None


def test_codex_is_refused_full_mode_and_asks_like_any_cloud_brain(tmp_path, policy, home) -> None:
    cloud, _, cdx, _ = service(tmp_path, policy, home, BOTH)
    with pytest.raises(ToolError) as refused:
        cloud.prepare("do it", brain="codex", mode="full", by_user=True, workdir=home / "project")
    assert refused.value.code in ("mode_unavailable", "mode_not_allowed") and cdx.requests == []
    assert cloud.prepare("t", brain="codex", by_user=True).preapproved is False  # ask = "always" unless the profile says otherwise
    assert cloud.prepare("t", brain="codex", by_user=False).preapproved is False


def test_a_codex_run_is_not_counted_against_the_money_budget_and_says_so(tmp_path, policy, home) -> None:
    cloud, _, _, audit = service(tmp_path, policy, home, BOTH, budget_per_day_usd=1.0, budget_per_request_usd=0.5)
    audit.log("cloud_run", cost_usd=5.0)  # today's money is spent
    with pytest.raises(ToolError) as over:
        cloud.prepare("t", brain="claude", by_user=True)
    assert over.value.code == "budget_exceeded"
    request = cloud.prepare("t", brain="codex", by_user=True, folders=[str(home / "project")])
    details = dict(cloud.describe(request)[1])
    assert "Budget" not in details and "ChatGPT plan" in details["Cost"] and "no network" in details["Mode"]
    assert "none" in dict(cloud.describe(cloud.prepare("t", brain="codex", mode="workspace", by_user=True))[1])["Network"]
    as_claude = dataclasses.replace(request, brain="claude")
    assert "Budget" in dict(cloud.describe(as_claude)[1]) and "no network" not in dict(cloud.describe(as_claude)[1])["Mode"]


def test_a_codex_brain_without_the_backend_is_a_clear_refusal(tmp_path, policy, home) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")
    cloud = CloudService(policy, CloudConfig(), Recorder("claude-code"), audit, brains=brains_file(tmp_path, BOTH))
    with pytest.raises(ToolError) as refused:
        cloud.prepare("t", brain="codex", by_user=True)
    assert refused.value.code == "unavailable"


def test_codex_own_folder_is_private_to_every_brain(policy, home) -> None:
    (home / ".codex/auth.json").write_text("{}")
    assert not policy.is_readable(home / ".codex/auth.json") and not policy.is_readable(home / ".codex")


def test_gemini_folder_is_private_and_blocked_for_codex(tmp_path, policy, home) -> None:
    creds = home / ".gemini/oauth_creds.json"
    nested = home / ".gemini/antigravity-cli/settings.json"
    nested.parent.mkdir(parents=True)
    creds.write_text('{"kind": "synthetic-fixture"}\n')
    nested.write_text('{"profile": "SYNTHETIC_GEMINI_CFG"}\n')
    (home / "gemini-link").symlink_to(home / ".gemini", target_is_directory=True)
    (home / "project/gemini-link").symlink_to(home / ".gemini", target_is_directory=True)
    (home / "project/gemini_helper.py").write_text("print('unrelated')\n")

    assert not policy.is_readable(home / ".gemini")
    assert not policy.is_readable(creds)
    assert not policy.is_readable(nested)
    assert policy.is_readable(home / "project/gemini_helper.py")

    cloud, _, cdx, _ = service(tmp_path, policy, home, BOTH)
    for bad in ("~/.gemini", "~/.gemini/antigravity-cli", "~/gemini-link"):
        with pytest.raises(ToolError) as refused:
            cloud.prepare("inspect", brain="codex", folders=[bad], by_user=True)
        assert refused.value.code == "denied_path"
    assert cdx.requests == []

    # Sharing ~/project with a symlink to ~/.gemini keeps ~/.gemini closed under :root="deny".
    fake, _ = run(policy, tmp_path, CloudRequest(task="inspect", folders=(home / "project",)))
    table = rules(fake.args)
    assert table[":root"] == "deny" and table[str(home / "project")] == "read"
    assert str(home / ".gemini") not in [k for k, v in table.items() if v != "deny"]
    assert str(home / "project/gemini_helper.py") not in table  # unrelated file stays readable under project

    # Even if a denied path under ~/.gemini lies inside an opened root (e.g. direct backend check),
    # CodexBackend._private_inside explicitly adds it to the deny table.
    real_home = home.resolve()
    home_table = rules(backend(policy, tmp_path, fake)._arguments(CloudRequest(task="t", folders=(real_home,)), tmp_path / "cwd", None))
    assert home_table[str(real_home / ".gemini")] == "deny"


def test_the_general_default_model_is_not_handed_to_codex(tmp_path, policy, home) -> None:
    # cloud.toml's default_model names a Claude model; live, Codex refused "sonnet" (2026-11-30).
    cloud, claude, cdx, _ = service(tmp_path, policy, home, BOTH, default_model="sonnet")
    assert cloud.prepare("t", brain="codex", by_user=True).model is None
    assert cloud.prepare("t", brain="claude", by_user=True).model == "sonnet"
    assert cloud.prepare("t", brain="codex", by_user=True, model="gpt-5.5-codex").model == "gpt-5.5-codex"  # the user's own choice
    assert "Codex's own default" in dict(cloud.describe(cloud.prepare("t", brain="codex", by_user=True))[1])["Model"]


def test_exec_answer_and_denial_are_not_correlated_managed_evidence(peer):
    events = EVENTS[:-1] + [{"type": "item.completed", "item": {"status": "declined"}}] + EVENTS[-1:]
    result = parse_events(stream(events).encode(), CloudRequest(task="fixture"))
    assert result.ok and result.denials == 1
    fixture = peer(adapter())
    t = fixture.turn()
    assert fixture.d.delivery(t).state == "request_accepted"
    assert fixture.d.frame(t, stream(events).encode()).state == "unknown"
    assert not fixture.d.inspect(t.run)["attempts"][0]["outcome"]
