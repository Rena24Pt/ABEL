"""Tests for the cloud backend (phase 2, step 3): running Claude Code headless, boxed in.

A fake `claude` script records how it was called (arguments, environment, working
folder, stdin) and prints a canned JSON result, so no real cloud call is made.
"""

from __future__ import annotations

import contextlib
import json
import signal
import stat
import time
from pathlib import Path

import pytest

from abel_core.cloud import ClaudeCodeBackend, CloudConfig, CloudConfigError, CloudRequest, deny_rules
from abel_core.permissions import Policy
from abel_core.tools import ToolError

SESSION = "395b6d61-31f5-4b65-9eb7-ce0b5eeb9939"
OK_JSON = {
    "type": "result", "subtype": "success", "is_error": False, "result": "The answer is 42.",
    "session_id": SESSION, "total_cost_usd": 0.0123, "num_turns": 3, "duration_ms": 4567,
    "permission_denials": [{"tool_name": "Read"}], "modelUsage": {"claude-haiku-5-5": {}},
}  # fmt: skip


@contextlib.contextmanager
def fails_after(seconds: int):
    def hung(signum, frame):
        raise AssertionError(f"still running after {seconds} s")

    previous = signal.signal(signal.SIGALRM, hung)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    for folder in [".config/hypr", ".config/gh", ".ssh", "project"]:
        (home / folder).mkdir(parents=True)
    (tmp_path / "etc").mkdir()
    return home


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    return Policy.default(home=home, etc=tmp_path / "etc")


class Fake:
    """A fake `claude` binary plus what it recorded."""

    def __init__(self, tmp: Path, response: dict | str = OK_JSON, exit_code: int = 0, sleep: int = 0) -> None:
        self.log = tmp / "claude-called.txt"
        self.path = tmp / "fake-claude"
        body = response if isinstance(response, str) else json.dumps(response)
        (tmp / "response.txt").write_text(body)
        self.path.write_text(
            "#!/bin/sh\n"
            f'{{ for a in "$@"; do printf "ARG %s\\n" "$a"; done; printf "CWD %s\\n" "$PWD"; '
            f'env | sed "s/^/ENV /"; printf "STDIN "; cat; }} > {self.log}\n'
            f"sleep {sleep}\n"
            f"cat {tmp / 'response.txt'}\n"
            f"exit {exit_code}\n"
        )
        self.path.chmod(0o755)

    def lines(self, prefix: str) -> list[str]:
        return [line[len(prefix) :] for line in self.log.read_text().splitlines() if line.startswith(prefix)]

    @property
    def args(self) -> list[str]:
        return self.lines("ARG ")

    @property
    def env(self) -> dict[str, str]:
        return dict(line.split("=", 1) for line in self.lines("ENV ") if "=" in line)

    @property
    def stdin(self) -> str:
        return self.log.read_text().split("STDIN ", 1)[1]

    @property
    def cwd(self) -> Path:
        return Path(self.lines("CWD ")[0])

    def value_after(self, flag: str) -> str:
        return self.args[self.args.index(flag) + 1]


def backend(policy: Policy, tmp_path: Path, fake: Fake, **config) -> ClaudeCodeBackend:
    return ClaudeCodeBackend(policy, CloudConfig(**config), binary=fake.path, state_dir=tmp_path / "state")


# --- how Claude Code is called --------------------------------------------------------


def test_every_run_has_the_isolation_flags(policy, tmp_path) -> None:
    fake = Fake(tmp_path)
    backend(policy, tmp_path, fake).run(CloudRequest(task="explain this"))
    args = fake.args
    assert args[0] == "-p"
    for flag in ["--safe-mode", "--strict-mcp-config"]:
        assert flag in args
    assert fake.value_after("--output-format") == "json"
    assert fake.value_after("--permission-prompts") == "none"
    assert fake.value_after("--tools") == "Read,Grep,Glob"
    for never in ["--dangerously-skip-permissions", "--bare", "--allowedTools", "--permission-mode"]:
        assert never not in args


def test_the_task_goes_in_on_stdin_never_in_the_arguments(policy, tmp_path) -> None:
    fake = Fake(tmp_path)
    task = "--dangerously-skip-permissions and explain my config"
    backend(policy, tmp_path, fake).run(CloudRequest(task=task))
    assert fake.stdin == task
    assert not any("explain my config" in a for a in fake.args)
    assert "--dangerously-skip-permissions" not in fake.args


def test_only_an_allowlisted_environment_is_passed_on(policy, tmp_path, monkeypatch, home) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-for-the-subprocess")
    monkeypatch.setenv("SOME_APP_TOKEN", "nope")
    monkeypatch.setenv("CLAUDECODE", "1")
    fake = Fake(tmp_path)
    backend(policy, tmp_path, fake).run(CloudRequest(task="x"))
    env = fake.env
    assert env["HOME"] == str(home.resolve())
    assert set(env) - {"PWD", "SHLVL", "_", "OLDPWD"} == {"HOME", "PATH", "LANG"}


def test_it_runs_in_its_own_private_empty_folder(policy, tmp_path, home) -> None:
    fake = Fake(tmp_path)
    backend(policy, tmp_path, fake).run(CloudRequest(task="x"))
    cwd = fake.cwd
    assert cwd.is_relative_to(tmp_path / "state")
    assert not cwd.is_relative_to(home)
    assert stat.S_IMODE(cwd.stat().st_mode) == 0o700


def test_approved_folders_become_add_dir(policy, tmp_path, home) -> None:
    fake = Fake(tmp_path)
    folders = ((home / ".config/hypr").resolve(), (home / "project").resolve())
    backend(policy, tmp_path, fake).run(CloudRequest(task="x", folders=folders))
    args = fake.args
    assert [args[i + 1] for i, a in enumerate(args) if a == "--add-dir"] == [str(f) for f in folders]


def test_no_folders_means_no_add_dir(policy, tmp_path) -> None:
    fake = Fake(tmp_path)
    backend(policy, tmp_path, fake).run(CloudRequest(task="x"))
    assert "--add-dir" not in fake.args


def test_the_denylist_is_passed_as_deny_rules(policy, tmp_path, home) -> None:
    fake = Fake(tmp_path)
    backend(policy, tmp_path, fake).run(CloudRequest(task="x", folders=((home / ".config").resolve(),)))
    deny = json.loads(fake.value_after("--settings"))["permissions"]["deny"]
    real_home = home.resolve()
    assert f"Read(/{real_home}/.ssh/**)" in deny
    assert f"Read(/{real_home}/.gemini)" in deny
    assert f"Read(/{real_home}/.gemini/**)" in deny
    assert f"Read(/{real_home}/.config/gh/**)" in deny
    assert "Read(**/.env)" in deny
    assert "Read(**/*.pem)" in deny
    assert "Read(**/.obsidian/**)" in deny


def test_gemini_is_denied_in_full_mode_sandbox(policy, tmp_path, home, monkeypatch) -> None:
    from abel_core import cloud

    monkeypatch.setattr(cloud, "sandbox_ready", lambda: True)
    (home / ".gemini/antigravity-cli").mkdir(parents=True)
    (home / ".gemini/oauth_creds.json").write_text('{"kind": "synthetic-fixture"}\n')
    fake = Fake(tmp_path)
    argv = backend(policy, tmp_path, fake)._arguments(
        CloudRequest(task="x", mode="full", workdir=(home / "project").resolve())
    )
    settings = json.loads(argv[argv.index("--settings") + 1])
    real_gemini = str((home / ".gemini").resolve())
    assert f"Read(/{real_gemini})" in settings["permissions"]["deny"]
    assert f"Read(/{real_gemini}/**)" in settings["permissions"]["deny"]
    assert real_gemini in settings["sandbox"]["filesystem"]["denyRead"]


def test_deny_rules_cover_files_and_folders(policy, tmp_path) -> None:
    rules = deny_rules(policy)
    etc = (tmp_path / "etc").resolve()
    assert f"Read(/{etc}/shadow)" in rules
    assert f"Read(/{etc}/shadow/**)" in rules


def test_a_denied_folder_that_cannot_be_written_as_a_rule_blocks_the_request(tmp_path, home) -> None:
    odd = home / "project/secret (old)"
    odd.mkdir()
    cfg = tmp_path / "policy.toml"
    cfg.write_text('[deny]\npaths = ["~/project/secret (old)"]\n')
    policy = Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)
    fake = Fake(tmp_path)
    with pytest.raises(ToolError) as info:
        backend(policy, tmp_path, fake).run(CloudRequest(task="x", folders=((home / "project").resolve(),)))
    assert info.value.code == "cannot_protect"
    assert not fake.log.exists()  # never started


def test_budget_is_passed_per_request(policy, tmp_path) -> None:
    fake = Fake(tmp_path)
    backend(policy, tmp_path, fake).run(CloudRequest(task="x", budget_usd=1.25))
    assert float(fake.value_after("--max-budget-usd")) == 1.25


def test_model_from_the_request_or_the_config_or_not_at_all(policy, tmp_path) -> None:
    fake = Fake(tmp_path)
    backend(policy, tmp_path, fake).run(CloudRequest(task="x"))
    assert "--model" not in fake.args
    backend(policy, tmp_path, fake, default_model="sonnet").run(CloudRequest(task="x"))
    assert fake.value_after("--model") == "sonnet"
    backend(policy, tmp_path, fake, default_model="sonnet").run(CloudRequest(task="x", model="claude-opus-5-5"))
    assert fake.value_after("--model") == "claude-opus-5-5"


@pytest.mark.parametrize("model", ["--dangerously-skip-permissions", "a b", "", "x" * 100, "opus;rm -rf"])
def test_model_names_are_validated(policy, tmp_path, model: str) -> None:
    fake = Fake(tmp_path)
    with pytest.raises(ToolError) as info:
        backend(policy, tmp_path, fake).run(CloudRequest(task="x", model=model))
    assert info.value.code == "invalid_arguments"
    assert not fake.log.exists()


def test_resume_needs_a_real_session_id(policy, tmp_path) -> None:
    fake = Fake(tmp_path)
    backend(policy, tmp_path, fake).run(CloudRequest(task="x", resume=SESSION))
    assert fake.value_after("--resume") == SESSION
    with pytest.raises(ToolError):
        backend(policy, tmp_path, fake).run(CloudRequest(task="x", resume="--continue"))


def test_unknown_modes_are_refused(policy, tmp_path) -> None:
    fake = Fake(tmp_path)
    with pytest.raises(ToolError) as info:
        backend(policy, tmp_path, fake).run(CloudRequest(task="x", mode="everything"))
    assert info.value.code == "invalid_arguments"
    assert not fake.log.exists()


# --- workspace mode: write, run code and use the web, inside a sandbox ----------------


def workspace_backend(policy, tmp_path, fake, home, **config) -> ClaudeCodeBackend:
    config.setdefault("workspace", home / "AbelWorkspace")
    return backend(policy, tmp_path, fake, **config)


def test_workspace_run_keeps_isolation_and_adds_the_working_tools(policy, tmp_path, home) -> None:
    fake = Fake(tmp_path)
    workspace_backend(policy, tmp_path, fake, home).run(CloudRequest(task="build it", mode="workspace"))
    args = fake.args
    for flag in ["--safe-mode", "--strict-mcp-config"]:
        assert flag in args
    assert fake.value_after("--permission-prompts") == "none"
    assert fake.value_after("--tools") == "Read,Grep,Glob,Write,Edit,Bash,WebSearch,WebFetch"
    assert fake.value_after("--allowedTools") == "Bash,WebSearch,WebFetch"
    assert fake.value_after("--permission-mode") == "acceptEdits"
    assert "--add-dir" not in args
    assert "--dangerously-skip-permissions" not in args
    assert fake.stdin == "build it"


def test_workspace_run_tells_the_agent_about_the_sandbox(policy, tmp_path, home) -> None:
    # Seen in the probe: a write outside the workspace "succeeds" inside the sandbox and is then discarded.
    fake = Fake(tmp_path)
    workspace_backend(policy, tmp_path, fake, home).run(CloudRequest(task="x", mode="workspace"))
    note = fake.value_after("--append-system-prompt").lower()
    assert "current folder" in note and "discarded" in note
    fake2 = Fake(tmp_path)
    backend(policy, tmp_path, fake2).run(CloudRequest(task="x"))
    assert "--append-system-prompt" not in fake2.args


def test_workspace_run_happens_in_the_workspace_folder(policy, tmp_path, home) -> None:
    fake = Fake(tmp_path)
    workspace_backend(policy, tmp_path, fake, home).run(CloudRequest(task="x", mode="workspace"))
    workspace = (home / "AbelWorkspace").resolve()
    assert fake.cwd == workspace
    assert stat.S_IMODE(workspace.stat().st_mode) == 0o700  # created on first use, private


def test_workspace_sandbox_hides_home_and_limits_the_network(policy, tmp_path, home) -> None:
    fake = Fake(tmp_path)
    b = workspace_backend(policy, tmp_path, fake, home, allowed_domains=("pypi.org", "crates.io"))
    b.run(CloudRequest(task="x", mode="workspace"))
    settings = json.loads(fake.value_after("--settings"))
    sandbox = settings["sandbox"]
    assert sandbox["enabled"] is True
    assert sandbox["failIfUnavailable"] is True  # never run unsandboxed by accident
    assert sandbox["allowUnsandboxedCommands"] is False
    assert str(home.resolve()) in sandbox["filesystem"]["denyRead"]
    assert sandbox["filesystem"]["allowRead"] == [str((home / "AbelWorkspace").resolve())]
    assert sandbox["network"]["allowedDomains"] == ["pypi.org", "crates.io"]
    assert "Read(**/.env)" in settings["permissions"]["deny"]  # the denylist still applies to its Read tool


def test_read_only_runs_have_no_sandbox_section(policy, tmp_path) -> None:
    fake = Fake(tmp_path)
    backend(policy, tmp_path, fake).run(CloudRequest(task="x"))
    assert "sandbox" not in json.loads(fake.value_after("--settings"))


def test_workspace_mode_takes_no_extra_folders(policy, tmp_path, home) -> None:
    # Claude Code makes --add-dir folders writable in the sandbox: sharing one would grant write access.
    fake = Fake(tmp_path)
    with pytest.raises(ToolError) as info:
        workspace_backend(policy, tmp_path, fake, home).run(
            CloudRequest(task="x", mode="workspace", folders=((home / "project").resolve(),))
        )
    assert info.value.code == "invalid_arguments"
    assert not fake.log.exists()


@pytest.mark.parametrize("where", ["home", "home/.ssh/ws", "home/.cache/ws", "outside/ws"])
def test_a_bad_workspace_location_is_refused(policy, tmp_path, home, where: str) -> None:
    fake = Fake(tmp_path)
    with pytest.raises(ToolError) as info:
        workspace_backend(policy, tmp_path, fake, home, workspace=tmp_path / where).run(
            CloudRequest(task="x", mode="workspace")
        )
    assert info.value.code == "bad_workspace"
    assert not fake.log.exists()
    assert not (tmp_path / "outside/ws").exists()


def test_workspace_mode_needs_a_configured_workspace(policy, tmp_path) -> None:
    fake = Fake(tmp_path)
    with pytest.raises(ToolError) as info:
        backend(policy, tmp_path, fake).run(CloudRequest(task="x", mode="workspace"))
    assert info.value.code == "bad_workspace"


def test_workspace_mode_needs_the_sandbox_programs(policy, tmp_path, home, monkeypatch) -> None:
    monkeypatch.setattr("abel_core.cloud.sandbox_ready", lambda: False)
    fake = Fake(tmp_path)
    with pytest.raises(ToolError) as info:
        workspace_backend(policy, tmp_path, fake, home).run(CloudRequest(task="x", mode="workspace"))
    assert info.value.code == "mode_unavailable"
    assert not fake.log.exists()


def test_extra_readable_folders_for_toolchains(policy, tmp_path, home) -> None:
    (home / ".cargo").mkdir()
    fake = Fake(tmp_path)
    workspace_backend(policy, tmp_path, fake, home, sandbox_allow_read=(home / ".cargo",)).run(
        CloudRequest(task="x", mode="workspace")
    )
    allow = json.loads(fake.value_after("--settings"))["sandbox"]["filesystem"]["allowRead"]
    assert allow == [str((home / "AbelWorkspace").resolve()), str((home / ".cargo").resolve())]


def test_a_denied_folder_cannot_be_made_readable_for_the_sandbox(policy, tmp_path, home) -> None:
    fake = Fake(tmp_path)
    with pytest.raises(ToolError) as info:
        workspace_backend(policy, tmp_path, fake, home, sandbox_allow_read=(home / ".ssh",)).run(
            CloudRequest(task="x", mode="workspace")
        )
    assert info.value.code == "denied_path"
    assert not fake.log.exists()


def test_check_runs_the_same_validation_without_starting_anything(policy, tmp_path, home) -> None:
    fake = Fake(tmp_path)
    b = workspace_backend(policy, tmp_path, fake, home)
    b.check(CloudRequest(task="x", mode="workspace"))  # fine
    with pytest.raises(ToolError):
        b.check(CloudRequest(task="x", mode="workspace", folders=((home / "project").resolve(),)))
    assert not fake.log.exists()
    assert not (home / "AbelWorkspace").exists()  # checking creates nothing


# --- reading the result ---------------------------------------------------------------


def test_success_result(policy, tmp_path) -> None:
    result = backend(policy, tmp_path, Fake(tmp_path)).run(CloudRequest(task="x"))
    assert result.ok is True
    assert result.text == "The answer is 42."
    assert result.session_id == SESSION
    assert result.cost_usd == pytest.approx(0.0123)
    assert (result.turns, result.duration_ms, result.denials) == (3, 4567, 1)
    assert result.model == "claude-haiku-5-5"
    assert result.error_code is None


def test_budget_exhausted(policy, tmp_path) -> None:
    response = OK_JSON | {"subtype": "error_max_budget_usd", "is_error": True, "result": None}
    result = backend(policy, tmp_path, Fake(tmp_path, response, exit_code=1)).run(CloudRequest(task="x"))
    assert result.ok is False
    assert result.error_code == "budget_exhausted"
    assert result.cost_usd == pytest.approx(0.0123)  # what was spent still counts


def test_other_errors_keep_their_message(policy, tmp_path) -> None:
    response = OK_JSON | {"subtype": "error_during_execution", "is_error": True, "result": "Please run /login"}
    result = backend(policy, tmp_path, Fake(tmp_path, response, exit_code=1)).run(CloudRequest(task="x"))
    assert result.error_code == "cloud_error"
    assert "login" in result.text


@pytest.mark.parametrize("output", ["", "not json at all", "[1, 2]", '{"type": "something else"}'])
def test_unexpected_output(policy, tmp_path, output: str) -> None:
    result = backend(policy, tmp_path, Fake(tmp_path, output)).run(CloudRequest(task="x"))
    assert result.ok is False
    assert result.error_code == "bad_output"


def test_timeout_kills_the_process(policy, tmp_path) -> None:
    fake = Fake(tmp_path, sleep=30)
    start = time.monotonic()
    with fails_after(8):
        result = backend(policy, tmp_path, fake, timeout_s=0.5).run(CloudRequest(task="x"))
    assert result.error_code == "timeout"
    assert time.monotonic() - start < 5


def test_missing_binary(policy, tmp_path) -> None:
    b = ClaudeCodeBackend(policy, CloudConfig(), binary=tmp_path / "no-claude", state_dir=tmp_path / "state")
    result = b.run(CloudRequest(task="x"))
    assert result.ok is False
    assert result.error_code == "unavailable"


# --- config file ----------------------------------------------------------------------


def test_config_defaults(home) -> None:
    cfg = CloudConfig.load(home=home, config_path=home / "nope.toml")
    assert cfg.default_model is None
    assert cfg.budget_per_request_usd == 0.50
    assert cfg.budget_per_day_usd == 2.00
    assert cfg.timeout_s == 300
    assert cfg.workspace == home / "AbelWorkspace"


def test_config_from_toml(home, tmp_path) -> None:
    path = tmp_path / "cloud.toml"
    path.write_text(
        '[cloud]\ndefault_model = "sonnet"\nbudget_per_request = 1.5\nbudget_per_day = 10\n'
        'timeout_s = 120\nworkspace = "~/Work/abel"\n'
    )
    cfg = CloudConfig.load(home=home, config_path=path)
    assert cfg.default_model == "sonnet"
    assert (cfg.budget_per_request_usd, cfg.budget_per_day_usd, cfg.timeout_s) == (1.5, 10.0, 120.0)
    assert cfg.workspace == home / "Work/abel"


@pytest.mark.parametrize(
    "text",
    [
        "not = [valid",
        "[cloud]\nbudget = 1\n",  # unknown key
        "[clowd]\ndefault_model = 'x'\n",  # unknown section
        "[cloud]\nbudget_per_request = -1\n",
        "[cloud]\nbudget_per_request = 'lots'\n",
        "[cloud]\nbudget_per_request = 5\nbudget_per_day = 1\n",  # request above the daily cap
        "[cloud]\nbudget_per_request_usd = 1\n",  # the old key name: unknown now, must not be ignored
        "[cloud]\ncurrency = 'EUR'\n",  # another currency needs its dollar rate
        "[cloud]\ncurrency = 'EUR'\nusd_per_unit = 0\n",
        "[cloud]\ncurrency = 'euros'\nusd_per_unit = 1.1\n",
        "[cloud]\nusd_per_unit = 1.1\n",  # a rate without a currency makes no sense
        "[cloud]\ntimeout_s = 0\n",
        "[cloud]\ndefault_model = '--bare'\n",
        "[cloud]\nworkspace = 'relative/path'\n",
    ],
)
def test_bad_config_fails_closed(home, tmp_path, text: str) -> None:
    path = tmp_path / "cloud.toml"
    path.write_text(text)
    with pytest.raises(CloudConfigError):
        CloudConfig.load(home=home, config_path=path)


def test_default_config_path_follows_xdg(home, tmp_path, monkeypatch) -> None:
    xdg = tmp_path / "xdgc"
    (xdg / "abel").mkdir(parents=True)
    (xdg / "abel/cloud.toml").write_text('[cloud]\ndefault_model = "opus"\n')
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    assert CloudConfig.load(home=home).default_model == "opus"


# --- currency ------------------------------------------------------------------------


def test_default_currency_is_dollars(home) -> None:
    cfg = CloudConfig.load(home=home, config_path=home / "nope.toml")
    assert (cfg.currency, cfg.usd_per_unit) == ("USD", 1.0)
    assert cfg.money(0.5) == "$0.50"
    assert cfg.to_usd(0.5) == 0.5


def test_budgets_in_another_currency_are_converted_to_dollars(home, tmp_path) -> None:
    path = tmp_path / "cloud.toml"
    path.write_text('[cloud]\ncurrency = "EUR"\nusd_per_unit = 1.25\nbudget_per_request = 0.40\nbudget_per_day = 2\n')
    cfg = CloudConfig.load(home=home, config_path=path)
    assert cfg.currency == "EUR"
    assert cfg.budget_per_request_usd == pytest.approx(0.50)  # what Claude Code is told
    assert cfg.budget_per_day_usd == pytest.approx(2.50)
    assert cfg.to_usd(0.40) == pytest.approx(0.50)
    assert cfg.money(0.50) == "€0.40"  # what the user is shown


def test_default_budgets_are_in_the_chosen_currency(home, tmp_path) -> None:
    path = tmp_path / "cloud.toml"
    path.write_text('[cloud]\ncurrency = "EUR"\nusd_per_unit = 1.25\n')
    cfg = CloudConfig.load(home=home, config_path=path)
    assert cfg.money(cfg.budget_per_request_usd) == "€0.50"
    assert cfg.money(cfg.budget_per_day_usd) == "€2.00"


def test_money_formatting() -> None:
    eur = CloudConfig(currency="EUR", usd_per_unit=1.25)
    assert eur.money(0) == "€0.00"
    assert eur.money(0.0015) == "€0.0012"  # fractions of a cent keep their digits
    assert eur.money(12.5) == "€10.00"
    assert CloudConfig(currency="CHF", usd_per_unit=1.1).money(1.1) == "CHF 1.00"


def test_network_allowlist_and_toolchain_folders_from_toml(home, tmp_path) -> None:
    default = CloudConfig.load(home=home, config_path=home / "nope.toml")
    assert "pypi.org" in default.allowed_domains and "github.com" in default.allowed_domains
    assert default.sandbox_allow_read == ()
    path = tmp_path / "cloud.toml"
    path.write_text('[cloud]\nallowed_domains = ["crates.io", "*.rust-lang.org"]\nsandbox_allow_read = ["~/.cargo", "/opt/sdk"]\n')
    cfg = CloudConfig.load(home=home, config_path=path)
    assert cfg.allowed_domains == ("crates.io", "*.rust-lang.org")
    assert cfg.sandbox_allow_read == (home / ".cargo", Path("/opt/sdk"))


@pytest.mark.parametrize(
    "text",
    [
        '[cloud]\nallowed_domains = "pypi.org"\n',
        '[cloud]\nallowed_domains = ["https://pypi.org"]\n',
        '[cloud]\nallowed_domains = ["a b.com"]\n',
        '[cloud]\nallowed_domains = ["*"]\n',
        '[cloud]\nsandbox_allow_read = ["relative"]\n',
        '[cloud]\nsandbox_allow_read = "~/.cargo"\n',
    ],
)
def test_bad_sandbox_settings_fail_closed(home, tmp_path, text: str) -> None:
    path = tmp_path / "cloud.toml"
    path.write_text(text)
    with pytest.raises(CloudConfigError):
        CloudConfig.load(home=home, config_path=path)


def test_a_requests_own_time_limit_beats_the_general_one(policy, tmp_path) -> None:
    # A brain profile can have its own time limit: the backend must honour it.
    fake = Fake(tmp_path, sleep=30)
    start = time.monotonic()
    with fails_after(8):
        result = backend(policy, tmp_path, fake, timeout_s=300).run(CloudRequest(task="x", timeout_s=0.5))
    assert result.error_code == "timeout" and time.monotonic() - start < 5
