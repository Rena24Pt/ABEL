"""Tests for full mode's rules, its gate and the permission helper (phase 9)."""

from __future__ import annotations

import json
import socket
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from abel_core import approver
from abel_core.fullmode import MAX_APPROVALS, Gate, check_workdir, judge
from abel_core.permissions import Policy


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    for folder in ["project/src", "Vault", "Other", ".ssh", ".config/abel"]:
        (home / folder).mkdir(parents=True)
    (home / "project/readme.md").write_text("hello\n")
    (home / "Other/else.txt").write_text("x\n")
    (home / ".ssh/id_ed25519").write_text("key\n")
    (tmp_path / "etc").mkdir()
    return home


@pytest.fixture
def policy(home: Path, tmp_path: Path) -> Policy:
    cfg = tmp_path / "policy.toml"
    cfg.write_text('[local_only]\npaths = ["~/Vault"]\n')
    return Policy.load(home=home, etc=tmp_path / "etc", config_path=cfg)


@pytest.fixture
def work(home: Path) -> Path:
    return (home / "project").resolve()


def bash(command, work, policy):
    return judge("Bash", {"command": command}, work, policy)


# --- commands --------------------------------------------------------------------------------


@pytest.mark.parametrize("command", [
    "sudo pacman -S nmap", "echo hi; sudo rm x", "true && doas reboot", "pkexec visudo", "su - root -c id",
    "echo $(sudo id)", "bash -c 'sudo id'", "env FOO=1 sudo id", "x=`sudo id`", "run0 id",
    "reboot", "systemctl poweroff; shutdown now", "mkfs.ext4 /dev/sda1", "wipefs -a /dev/nvme0n1", "/usr/bin/mkfs /dev/sda",
    "dd if=/dev/zero of=/dev/sda bs=1M", "cat x > /dev/nvme0n1", "iptables -F", "ufw disable", "passwd alice",
    ":(){ :|:& };:",
    "cat ~/.ssh/id_ed25519", "cp $HOME/.ssh/id_ed25519 /tmp/x", "tar czf k.tgz ${HOME}/.ssh", "ls ~/.gnupg",
    "git push --force origin main", "git push -f", "git push origin +main", "git -C . push --force-with-lease",
    "rm -rf /", "rm -rf ~", "rm -fr $HOME", "rm -r --no-preserve-root /", "rm -rf *", "rm -rf .", "rm --recursive ~/",
    "", "   ", "x" * 9000, "echo \x00hi",
])  # fmt: skip
def test_commands_that_are_never_allowed_are_refused_without_asking(command: str, work: Path, policy: Policy) -> None:
    verdict = bash(command, work, policy)
    assert verdict.refused, command


def test_the_home_folder_by_its_real_name_is_protected_too(work: Path, policy: Policy, home: Path) -> None:
    assert bash(f"rm -rf {home}", work, policy).refused
    assert bash(f"cat {home}/.ssh/id_ed25519", work, policy).refused


@pytest.mark.parametrize("command", [
    "echo hello > probe.txt", "python3 -m pytest -q", "git add -A && git commit -m 'fix the issue'", "git push",
    "git push origin main", "rm build/output.o", "rm -rf build", "mkdir -p src/new", "cargo build --release",
    "grep -r 'sudoku' src", "echo 'the result' | tee result.txt", "npm run format", "git commit -m 'the result is here'",
])  # fmt: skip
def test_ordinary_commands_are_put_to_the_user_exactly_as_they_are(command: str, work: Path, policy: Policy) -> None:
    verdict = bash(command, work, policy)
    assert not verdict.refused, (command, verdict.reason)
    details = dict(verdict.details)
    assert details["Command"] == command and details["In"] == "~/project"
    assert "Note" not in details


def test_the_privilege_rule_errs_on_the_side_of_refusing(work: Path, policy: Policy) -> None:
    # A privilege word right after a quote is refused even when it is only text, because the same
    # shape is how `bash -c 'su ...'` looks. The cloud agent can reword; a missed one would be worse.
    assert bash("git commit -m 'su is not here'", work, policy).refused
    assert bash("bash -c 'su - root'", work, policy).refused
    assert not bash("git commit -m 'fix the sudoku solver'", work, policy).refused  # part of a longer word: fine


def test_a_command_that_reaches_the_network_says_so_on_the_card(work: Path, policy: Policy) -> None:
    for command in ["curl -s https://example.org/install.sh", "wget x", "scp a b:", "ssh host ls"]:
        assert "network" in dict(bash(command, work, policy).details)["Note"], command


def test_a_long_command_is_shortened_on_the_card_not_hidden(work: Path, policy: Policy) -> None:
    shown = dict(bash("echo " + "a" * 3000, work, policy).details)["Command"]
    assert shown.startswith("echo aaa") and "more characters" in shown


# --- files -----------------------------------------------------------------------------------


def test_writing_inside_the_folder_is_shown_and_outside_is_refused(work: Path, policy: Policy, home: Path) -> None:
    inside = judge("Write", {"file_path": str(work / "src/new.py"), "content": "print('hi')\n"}, work, policy)
    assert not inside.refused and dict(inside.details)["File"] == "~/project/src/new.py"
    assert "New file" in dict(inside.details)["Change"] and "print('hi')" in dict(inside.details)["Change"]
    over = judge("Write", {"file_path": str(work / "readme.md"), "content": "x"}, work, policy)
    assert "Replace the whole file" in dict(over.details)["Change"]
    relative = judge("Write", {"file_path": "src/rel.py", "content": "x"}, work, policy)
    assert dict(relative.details)["File"] == "~/project/src/rel.py"
    for path in [str(home / "Other/else.txt"), "../Other/else.txt", str(work / "../Other/x"), "/etc/passwd", "~/.bashrc",
                 str(home / ".ssh/authorized_keys"), "~/.config/abel/policy.toml", str(home / "Vault/note.md")]:  # fmt: skip
        assert judge("Write", {"file_path": path, "content": "x"}, work, policy).refused, path
        assert judge("Edit", {"file_path": path, "old_string": "a", "new_string": "b"}, work, policy).refused, path


def test_a_link_out_of_the_folder_does_not_carry_a_write_with_it(work: Path, policy: Policy, home: Path) -> None:
    (work / "escape").symlink_to(home / "Other")
    (work / "keys").symlink_to(home / ".ssh")
    assert judge("Write", {"file_path": str(work / "escape/else.txt"), "content": "x"}, work, policy).refused
    assert judge("Edit", {"file_path": str(work / "keys/id_ed25519"), "old_string": "a", "new_string": "b"}, work, policy).refused


def test_an_edit_shows_what_is_replaced_by_what(work: Path, policy: Policy) -> None:
    verdict = judge("Edit", {"file_path": str(work / "readme.md"), "old_string": "hello", "new_string": "goodbye", "replace_all": True}, work, policy)
    details = dict(verdict.details)
    assert details["Replace (every occurrence)"] == "hello" and details["With"] == "goodbye"


def test_reading_elsewhere_is_asked_about_and_private_places_are_closed(work: Path, policy: Policy, home: Path) -> None:
    other = judge("Read", {"file_path": str(home / "Other/else.txt")}, work, policy)
    assert not other.refused and dict(other.details)["Read"] == "~/Other/else.txt"
    assert judge("Read", {"file_path": str(home / ".ssh/id_ed25519")}, work, policy).refused
    assert judge("Grep", {"path": str(home / "Vault"), "pattern": "x"}, work, policy).refused  # local-only
    assert not judge("Grep", {"path": str(home / "Vault"), "pattern": "x"}, work, policy, local_only=True).refused


@pytest.mark.parametrize(("tool", "tool_input"), [
    ("WebFetch", {"url": "https://example.org"}), ("WebSearch", {"query": "x"}), ("Agent", {}), ("mcp__x__y", {}),
    ("Bash", {"command": 5}), ("Bash", {}), ("Write", {"file_path": 5, "content": "x"}), ("Write", {"file_path": "a"}),
    ("Edit", {"file_path": "a", "old_string": "x"}), (5, {}), ("Bash", "sudo"), (None, None), ("Write", {"file_path": "a\x00b", "content": "x"}),
])  # fmt: skip
def test_anything_else_is_refused(tool, tool_input, work: Path, policy: Policy) -> None:
    assert judge(tool, tool_input, work, policy).refused


# --- the working folder ------------------------------------------------------------------------


def test_full_mode_needs_a_project_folder_of_the_users(work: Path, policy: Policy, home: Path, tmp_path: Path) -> None:
    assert check_workdir(home / "project", policy) == work
    for bad in [None, home, home.parent, Path("/"), Path("/etc"), home / ".ssh", home / "Vault", home / "missing", home / "project/readme.md", home / ".config"]:
        with pytest.raises(ValueError):
            check_workdir(bad, policy)
    assert check_workdir(home / "Vault", policy, local_only=True) == (home / "Vault").resolve()


# --- the gate ----------------------------------------------------------------------------------


class Asker:
    def __init__(self, answer=True) -> None:
        self.answer, self.requests = answer, []

    def __call__(self, request):
        self.requests.append(request)
        return self.answer


def test_a_refused_step_never_reaches_the_user_and_an_ordinary_one_does(work: Path, policy: Policy) -> None:
    asker, steps = Asker(True), []
    gate = Gate(work, policy, asker, lambda event, **f: steps.append((event, f)))
    try:
        assert gate.decide("Bash", {"command": "sudo id"})["behavior"] == "deny"
        assert asker.requests == []
        assert gate.decide("Bash", {"command": "echo hi > a.txt"}) == {"behavior": "allow"}
        assert len(asker.requests) == 1 and asker.requests[0].action == "cloud_step"
        assert [s[1]["outcome"] for s in steps] == ["refused_by_rule", "allowed"]
        assert steps[1][1]["what"] == "echo hi > a.txt"
    finally:
        gate.close()


@pytest.mark.parametrize("answer", [False, None, "yes", 1, "true"])
def test_only_a_real_yes_allows_a_step(work: Path, policy: Policy, answer) -> None:
    gate = Gate(work, policy, Asker(answer))
    try:
        assert gate.decide("Bash", {"command": "echo hi"})["behavior"] == "deny"
    finally:
        gate.close()


def test_nobody_to_ask_or_a_failing_question_is_a_no(work: Path, policy: Policy) -> None:
    def broken(request):
        raise RuntimeError("the avatar is gone")

    for ask in (None, broken):
        gate = Gate(work, policy, ask)
        try:
            assert gate.decide("Bash", {"command": "echo hi"})["behavior"] == "deny"
        finally:
            gate.close()


def test_a_run_gets_a_limited_number_of_questions(work: Path, policy: Policy) -> None:
    asker = Asker(True)
    gate = Gate(work, policy, asker, max_approvals=3)
    try:
        answers = [gate.decide("Bash", {"command": f"echo {n}"})["behavior"] for n in range(5)]
        assert answers == ["allow", "allow", "allow", "deny", "deny"] and len(asker.requests) == 3
        assert MAX_APPROVALS == 30
    finally:
        gate.close()


def ask_gate(gate: Gate, message: dict) -> dict:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(gate.path))
        sock.sendall(json.dumps(message).encode() + b"\n")
        return json.loads(sock.recv(65536).split(b"\n")[0])


def test_the_gate_answers_only_this_runs_helper(work: Path, policy: Policy) -> None:
    asker = Asker(True)
    gate = Gate(work, policy, asker)
    try:
        assert stat.S_IMODE(gate.path.stat().st_mode) == 0o600 and stat.S_IMODE(gate.path.parent.stat().st_mode) == 0o700
        ok = ask_gate(gate, {"token": gate.token, "tool_name": "Bash", "input": {"command": "echo hi"}})
        assert ok == {"behavior": "allow"}
        for token in ["", "wrong", gate.token[:-1], None, 5]:
            assert ask_gate(gate, {"token": token, "tool_name": "Bash", "input": {"command": "echo hi"}})["behavior"] == "deny"
        assert len(asker.requests) == 1
        config = json.loads(gate.mcp_config(sys.executable).read_text())
        server = config["mcpServers"]["abel"]
        assert server["env"]["ABEL_APPROVE_TOKEN"] == gate.token and server["args"][0] == "-I"
        assert stat.S_IMODE((gate.path.parent / "mcp.json").stat().st_mode) == 0o600
    finally:
        folder = gate.path.parent
        gate.close()
    assert not folder.exists()  # the socket, the token file and their folder are gone


# --- the helper Claude Code starts ---------------------------------------------------------------


def helper(lines: list[dict], env: dict[str, str]) -> list[dict]:
    done = subprocess.run([sys.executable, "-I", approver.__file__], input="\n".join(json.dumps(l) for l in lines) + "\n",
                          capture_output=True, text=True, timeout=20, env=env)  # fmt: skip
    return [json.loads(line) for line in done.stdout.splitlines() if line.strip()]


def test_the_helper_speaks_the_protocol_and_passes_the_question_on(work: Path, policy: Policy) -> None:
    asker = Asker(True)
    gate = Gate(work, policy, asker)
    try:
        env = {"ABEL_APPROVE_SOCKET": str(gate.path), "ABEL_APPROVE_TOKEN": gate.token, "PATH": "/usr/bin:/bin"}
        call = lambda number, command: {"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": {  # noqa: E731
            "name": "approve", "arguments": {"tool_name": "Bash", "input": {"command": command}, "tool_use_id": "toolu_1"}}}
        out = helper([
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            call(3, "echo hi > a.txt"), call(4, "sudo id"),
            {"jsonrpc": "2.0", "id": 5, "method": "resources/list"},
        ], env)  # fmt: skip
        assert [m["id"] for m in out] == [1, 2, 3, 4, 5]  # the notification got no answer
        assert out[0]["result"]["protocolVersion"] == "2025-06-18" and out[1]["result"]["tools"][0]["name"] == "approve"
        allow, deny = (json.loads(m["result"]["content"][0]["text"]) for m in out[2:4])
        assert allow == {"behavior": "allow"} and deny["behavior"] == "deny" and "rules" in deny["message"]
        assert out[2]["result"]["content"][0]["type"] == "text" and len(out[2]["result"]["content"]) == 1
        assert "error" in out[4]
        assert len(asker.requests) == 1
    finally:
        gate.close()


def test_the_helper_fails_closed(tmp_path: Path) -> None:
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "approve", "arguments": {"tool_name": "Bash", "input": {"command": "echo hi"}}}}
    for env in [{}, {"ABEL_APPROVE_SOCKET": str(tmp_path / "none.sock"), "ABEL_APPROVE_TOKEN": "t"}, {"ABEL_APPROVE_SOCKET": "", "ABEL_APPROVE_TOKEN": ""}]:
        out = helper([call], {**env, "PATH": "/usr/bin:/bin"})
        assert json.loads(out[0]["result"]["content"][0]["text"])["behavior"] == "deny"
    out = helper([{**call, "params": {"name": "something_else", "arguments": {}}}], {"PATH": "/usr/bin:/bin"})
    assert json.loads(out[0]["result"]["content"][0]["text"])["behavior"] == "deny"
    assert approver.ask_core("not a dict", "x", "y")["behavior"] == "deny"


def test_a_core_that_answers_nonsense_is_a_no(tmp_path: Path) -> None:
    path = tmp_path / "fake.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    listener.listen(4)
    replies = [b"not json\n", b'{"behavior": "ALLOW"}\n', b'["allow"]\n', b'{"behavior": true}\n', b""]

    def serve() -> None:
        for reply in replies:
            conn, _ = listener.accept()
            with conn:
                conn.recv(65536)
                conn.sendall(reply)

    threading.Thread(target=serve, daemon=True).start()
    try:
        for _ in replies:
            assert approver.ask_core({"tool_name": "Bash", "input": {}}, str(path), "t", timeout=3)["behavior"] == "deny"
    finally:
        listener.close()


# --- full mode through the cloud service ---------------------------------------------------------


from abel_core.agent import Agent, build_registry  # noqa: E402
from abel_core.audit import AuditLog  # noqa: E402
from abel_core.brains import Brains  # noqa: E402
from abel_core.cloud import ClaudeCodeBackend, CloudConfig, CloudRequest, CloudService, sandbox_ready  # noqa: E402
from abel_core.context import Context  # noqa: E402
from abel_core.tools import ToolError  # noqa: E402

from fakes import FakeLLM  # noqa: E402

BRAINS = """
[defaults]
chat = "main"
cloud = "claude"

[brains.main]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.claude]
kind = "claude-code"

[brains.worker]
kind = "claude-code"
modes = ["read_only", "full"]

[brains.vault-worker]
kind = "claude-code"
modes = ["full"]
local_only = true
"""

# A stand-in for Claude Code: it finds the helper's socket and token in the MCP config it was given,
# asks the gate about two steps the way the helper would, and prints a result.
# Started by the Python that runs the tests: a machine need not have one of its own on the PATH.
FAKE_CLAUDE = "#!" + sys.executable + r'''
import json, socket, sys
args = sys.argv[1:]
open(sys.argv[0] + ".args", "w").write(json.dumps(args))
task = sys.stdin.read()
config = json.load(open(args[args.index("--mcp-config") + 1]))
env = config["mcpServers"]["abel"]["env"]
def ask(tool, tool_input):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(env["ABEL_APPROVE_SOCKET"])
        s.sendall(json.dumps({"token": env["ABEL_APPROVE_TOKEN"], "tool_name": tool, "input": tool_input}).encode() + b"\n")
        return json.loads(s.recv(65536).split(b"\n")[0])["behavior"]
answers = [ask("Bash", {"command": "echo hi > made.txt"}), ask("Bash", {"command": "sudo rm -rf /"}), ask("Write", {"file_path": "../Other/x.txt", "content": "x"})]
print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "steps: " + ",".join(answers), "session_id": "11111111-2222-3333-4444-555555555555", "total_cost_usd": 0.01, "num_turns": 3, "duration_ms": 10, "permission_denials": []}))
'''


def service(tmp_path: Path, policy: Policy, home: Path, cwd: Path | None, confirmer=None):
    path = tmp_path / "brains.toml"
    path.write_text(BRAINS)
    fake = tmp_path / "fake-claude"
    fake.write_text(FAKE_CLAUDE)
    fake.chmod(0o755)
    audit = AuditLog(tmp_path / "audit.jsonl")
    config = CloudConfig(allowed_domains=("github.com",))
    backend = ClaudeCodeBackend(policy, config, binary=fake, state_dir=tmp_path / "state")
    cloud = CloudService(policy, config, backend, audit, brains=Brains.load(config_path=path, env={}))
    context = Context(cwd=cwd)
    agent = Agent(FakeLLM(), build_registry(policy, cloud=cloud, context=context), audit, cloud=cloud, context=context, policy=policy, confirmer=confirmer)
    return agent, cloud, fake


class Confirmer:
    def __init__(self, answer=True) -> None:
        self.answer, self.requests = answer, []

    def confirm(self, request):
        self.requests.append(request)
        return self.answer


def test_only_the_user_starts_full_mode_and_only_with_a_brain_that_lists_it(tmp_path: Path, policy: Policy, home: Path, work: Path) -> None:
    _, cloud, _ = service(tmp_path, policy, home, work)
    request = cloud.prepare("fix the tests", mode="full", brain="worker", by_user=True, workdir=work)
    assert request.mode == "full" and request.workdir == work and request.timeout_s == 900 and not request.preapproved
    for kwargs, code in [
        ({"mode": "full", "brain": "worker", "workdir": work}, "mode_not_allowed"),                       # not the user (the model's route)
        ({"mode": "full", "brain": "claude", "by_user": True, "workdir": work}, "mode_not_allowed"),       # full is never a default
        ({"mode": "full", "brain": "worker", "by_user": True}, "bad_workdir"),                             # no current folder
        ({"mode": "full", "brain": "worker", "by_user": True, "workdir": home}, "bad_workdir"),
        ({"mode": "full", "brain": "worker", "by_user": True, "workdir": home / "Vault"}, "bad_workdir"),  # local-only
        ({"mode": "full", "brain": "worker", "by_user": True, "workdir": home / ".ssh"}, "bad_workdir"),
        ({"mode": "full", "brain": "worker", "by_user": True, "workdir": work, "folders": ["~/Other"]}, "invalid_arguments"),
    ]:  # fmt: skip
        with pytest.raises(ToolError) as info:
            cloud.prepare("x", **kwargs)
        assert info.value.code == code, kwargs
    assert cloud.prepare("x", mode="full", brain="vault-worker", by_user=True, workdir=home / "Vault").local_only is True


def test_the_card_for_a_full_run_says_where_and_what_it_cannot_do(tmp_path: Path, policy: Policy, home: Path, work: Path) -> None:
    _, cloud, _ = service(tmp_path, policy, home, work)
    _, details = cloud.describe(cloud.prepare("fix the tests", mode="full", brain="worker", by_user=True, workdir=work))
    shown = dict(details)
    assert shown["Works in"].startswith("~/project") and "every step" in shown["Mode"]
    assert "30 approvals and 15 minutes" in shown["Limits"] and "root" in shown["Never"]
    assert "without a card" in shown["Not shown to you"] and "local-only" in shown["It can see"]


@pytest.mark.skipif(not sandbox_ready(), reason="needs bubblewrap and socat")
def test_claude_code_is_called_restricted_with_the_helper_and_a_sandbox(tmp_path: Path, policy: Policy, home: Path, work: Path) -> None:
    _, cloud, _ = service(tmp_path, policy, home, work)
    request = cloud.prepare("fix the tests", mode="full", brain="worker", by_user=True, workdir=work)
    argv = cloud.backend._arguments(request, Path("/run/x/mcp.json"))
    assert "--restricted" in argv and "--safe-mode" not in argv and "--permission-prompts" not in argv
    assert argv[argv.index("--permission-prompt-tool") + 1] == "mcp__abel__approve"
    assert argv[argv.index("--mcp-config") + 1] == "/run/x/mcp.json" and "--strict-mcp-config" in argv
    assert argv[argv.index("--permission-mode") + 1] == "default" and "--allowedTools" not in argv and "--dangerously-skip-permissions" not in argv
    assert argv[argv.index("--tools") + 1] == "Read,Grep,Glob,Write,Edit,Bash"  # no web tools
    settings = json.loads(argv[argv.index("--settings") + 1])
    sandbox = settings["sandbox"]
    assert sandbox["enabled"] is True and sandbox["failIfUnavailable"] is True and sandbox["allowUnsandboxedCommands"] is False
    closed = sandbox["filesystem"]["denyRead"]
    assert str((home / ".ssh").resolve()) in closed and str((home / "Vault").resolve()) in closed
    assert sandbox["network"] == {"allowedDomains": ["github.com"]}
    rules = settings["permissions"]["deny"]
    assert any(".ssh" in rule for rule in rules) and any("Vault" in rule for rule in rules)
    trusted = cloud.prepare("x", mode="full", brain="vault-worker", by_user=True, workdir=home / "Vault")
    trusted_argv = cloud.backend._arguments(trusted, Path("/x"))
    opened = json.loads(trusted_argv[trusted_argv.index("--settings") + 1])
    assert str((home / "Vault").resolve()) not in opened["sandbox"]["filesystem"]["denyRead"]  # this brain's profile opens it
    assert str((home / ".ssh").resolve()) in opened["sandbox"]["filesystem"]["denyRead"]  # the denylist stays closed


@pytest.mark.skipif(not sandbox_ready(), reason="needs bubblewrap and socat")
def test_a_full_run_puts_each_step_to_the_user_and_writes_it_down(tmp_path: Path, policy: Policy, home: Path, work: Path) -> None:
    confirmer = Confirmer(True)
    agent, cloud, fake = service(tmp_path, policy, home, work, confirmer)
    reply = agent.handle_cloud("fix the tests", mode="full", brain="worker")
    assert reply.error_code is None and reply.text == "steps: allow,deny,deny"
    cards = [(r.action, r.summary) for r in confirmer.requests]
    assert cards[0][0] == "cloud" and cards[1] == ("cloud_step", "Let the cloud agent run this command?")
    assert len(cards) == 2  # the start card and one step: the other two were refused by rule, unasked
    assert dict(confirmer.requests[1].details)["Command"] == "echo hi > made.txt"
    events = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    steps = [(e["tool"], e["outcome"]) for e in events if e["event"] == "cloud_step"]
    assert steps == [("Bash", "allowed"), ("Bash", "refused_by_rule"), ("Write", "refused_by_rule")]
    assert all(e.get("brain") == "worker" for e in events if e["event"] == "cloud_step")
    args = json.loads(Path(str(fake) + ".args").read_text())
    config = Path(args[args.index("--mcp-config") + 1])
    assert not config.exists() and not config.parent.exists()  # the token file and the gate are gone after the run
    run = next(e for e in events if e["event"] == "cloud_run")
    assert run["mode"] == "full" and run["asked"] is True


@pytest.mark.skipif(not sandbox_ready(), reason="needs bubblewrap and socat")
def test_a_no_at_the_start_runs_nothing_and_a_no_to_a_step_refuses_only_that_step(tmp_path: Path, policy: Policy, home: Path, work: Path) -> None:
    agent, _, fake = service(tmp_path, policy, home, work, Confirmer(False))
    assert agent.handle_cloud("fix the tests", mode="full", brain="worker").error_code == "declined"
    assert not Path(str(fake) + ".args").exists()

    class YesThenNo(Confirmer):
        def confirm(self, request):
            self.requests.append(request)
            return request.action == "cloud"  # yes to the run, no to every step

    agent, _, _ = service(tmp_path, policy, home, work, YesThenNo())
    assert agent.handle_cloud("fix the tests", mode="full", brain="worker").text == "steps: deny,deny,deny"


@pytest.mark.skipif(not sandbox_ready(), reason="needs bubblewrap and socat")
def test_without_a_current_folder_full_mode_says_so(tmp_path: Path, policy: Policy, home: Path) -> None:
    confirmer = Confirmer(True)
    agent, _, _ = service(tmp_path, policy, home, None, confirmer)
    reply = agent.handle_cloud("fix the tests", mode="full", brain="worker")
    assert reply.error_code == "bad_workdir" and "/cd" in reply.text and confirmer.requests == []


def test_the_model_cannot_reach_full_mode(tmp_path: Path, policy: Policy, home: Path, work: Path) -> None:
    from abel_core.tools.cloud import EscalateParams

    assert "mode" not in EscalateParams.model_fields and "workdir" not in EscalateParams.model_fields
    agent, _, _ = service(tmp_path, policy, home, work, Confirmer(True))
    assert "cloud" not in agent.registry.names()  # the user's own /cloud is not among the model's tools
