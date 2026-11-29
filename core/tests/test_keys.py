"""Tests for API keys (phase 2c, step 5): kept in their own private file, never shown or logged."""

from __future__ import annotations

import io
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from kiri_core.__main__ import main
from kiri_core.audit import AuditLog
from kiri_core.brains import BrainError, Brains
from kiri_core.context import Context
from kiri_core.keys import has_key, read_key, save_key
from kiri_core.llm import LLMConfig, LLMError, LocalLLM
from kiri_core.permissions import Policy
from kiri_core.session import Session

from fakes import FakeLLM, text

KEY = "kiri-test-" + "0123456789" + "abcdef"  # assembled: a fake
OTHER = "kiri-other-" + "9876543210" + "fedcba"

BRAINS = """
[brains.main]
kind = "tools"
url = "http://127.0.0.1:8080/v1"

[brains.venice]
kind = "tools"
url = "https://api.example.org/v1"
location = "remote"
model = "big-model"
key = "provider"
"""


def brains(tmp_path: Path, body: str = BRAINS) -> Brains:
    path = tmp_path / "brains.toml"
    path.write_text(body)
    return Brains.load(config_path=path, env={})


# --- the keys file -------------------------------------------------------------------------


def test_a_saved_key_reads_back_and_the_file_is_private(tmp_path) -> None:
    path = tmp_path / "kiri/keys.toml"
    save_key("provider", KEY, path)
    assert read_key("provider", path) == KEY and has_key("provider", path)
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700


def test_saving_one_key_keeps_the_others_and_replaces_the_same_name(tmp_path) -> None:
    path = tmp_path / "keys.toml"
    save_key("provider", KEY, path)
    save_key("second", OTHER, path)
    save_key("provider", OTHER + "x", path)
    assert (read_key("provider", path), read_key("second", path)) == (OTHER + "x", OTHER)


def test_a_missing_key_or_file(tmp_path) -> None:
    path = tmp_path / "keys.toml"
    assert not has_key("provider", path)
    with pytest.raises(BrainError) as info:
        read_key("provider", path)
    assert info.value.code == "no_key"
    save_key("second", OTHER, path)
    with pytest.raises(BrainError) as info:
        read_key("provider", path)
    assert info.value.code == "no_key" and OTHER not in str(info.value)


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o644])
def test_a_keys_file_others_can_read_is_refused(tmp_path, mode: int) -> None:
    path = tmp_path / "keys.toml"
    save_key("provider", KEY, path)
    path.chmod(mode)
    with pytest.raises(BrainError) as info:
        read_key("provider", path)
    assert info.value.code == "bad_key_file"
    assert not has_key("provider", path)


def test_a_keys_file_that_is_a_link_is_refused(tmp_path) -> None:
    real = tmp_path / "real.toml"
    save_key("provider", KEY, real)
    (tmp_path / "keys.toml").symlink_to(real)
    with pytest.raises(BrainError) as info:
        read_key("provider", tmp_path / "keys.toml")
    assert info.value.code == "bad_key_file"


@pytest.mark.parametrize(
    "body",
    ["not [toml", "provider = 'x'\n", "[keys]\nprovider = 5\n", "[keys]\nprovider = 'short'\n", "[keys]\n'Bad Name' = 'aaaaaaaaaaaa'\n",
     "[keys]\nprovider = 'aaaaaaaaaaaa'\n[extra]\nx = 1\n", "[keys]\nprovider = 'has space in it'\n"],
)  # fmt: skip
def test_a_broken_keys_file_fails_closed_without_showing_its_contents(tmp_path, body: str) -> None:
    path = tmp_path / "keys.toml"
    path.write_text(body)
    path.chmod(0o600)
    with pytest.raises(BrainError) as info:
        read_key("provider", path)
    assert info.value.code == "bad_key_file"
    assert "aaaaaaaaaaaa" not in str(info.value) and "has space" not in str(info.value)


@pytest.mark.parametrize("name, value", [("Bad Name", KEY), ("provider", "short"), ("provider", "with space " + KEY),
                                         ("provider", KEY + "\nsecond = 'x'"), ("provider", ""), ("provider", "k" * 600)])  # fmt: skip
def test_a_bad_name_or_key_is_not_saved(tmp_path, name: str, value: str) -> None:
    path = tmp_path / "keys.toml"
    with pytest.raises(BrainError):
        save_key(name, value, path)
    assert not path.exists()


def test_the_default_keys_file_is_in_the_kiri_config_folder(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    save_key("provider", KEY)
    assert (tmp_path / "kiri/keys.toml").exists()
    home = tmp_path / "home"
    home.mkdir()
    assert not Policy.default(home=home).is_readable(home / ".config/kiri/keys.toml")  # no tool can read it


# --- brains that use a key -----------------------------------------------------------------


def test_a_brain_names_its_key(tmp_path) -> None:
    assert brains(tmp_path).all["venice"].key == "provider"
    assert brains(tmp_path).all["main"].key is None


@pytest.mark.parametrize(
    "block",
    [
        'kind = "tools"\nurl = "http://api.example.org/v1"\nlocation = "remote"\nmodel = "m"\nkey = "provider"\n',  # key over http
        'kind = "tools"\nurl = "https://api.example.org/v1"\nlocation = "remote"\nkey = "provider"\n',  # no model named
        'kind = "tools"\nurl = "https://api.example.org/v1"\nlocation = "remote"\nmodel = "m"\nkey = "Bad Name"\n',
        'kind = "tools"\nurl = "https://api.example.org/v1"\nlocation = "remote"\nmodel = "m"\nkey = 5\n',
        'kind = "claude-code"\nkey = "provider"\n',
    ],
)
def test_bad_key_settings_fail_closed(tmp_path, block: str) -> None:
    with pytest.raises(BrainError):
        brains(tmp_path, BRAINS + "\n[brains.x]\n" + block)


def test_a_key_may_go_to_this_machine_over_plain_http(tmp_path) -> None:
    body = BRAINS + '\n[brains.x]\nkind = "tools"\nurl = "http://127.0.0.1:1234/v1"\nmodel = "m"\nkey = "provider"\n'
    assert brains(tmp_path, body).all["x"].key == "provider"


class Yes:
    def confirm(self, request) -> bool:
        return True


def make_session(tmp_path: Path, **kw) -> tuple[Session, object]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    s = Session(policy=Policy.default(home=home, etc=tmp_path / "etc"), audit=AuditLog(tmp_path / "audit.jsonl"),
                brains=brains(tmp_path), context=Context(), keys_path=tmp_path / "keys.toml", **kw)  # fmt: skip
    agent = s.agent()
    agent.confirmer = Yes()
    return s, agent


def test_the_key_reaches_the_model_client_and_nothing_else(tmp_path) -> None:
    save_key("provider", KEY, tmp_path / "keys.toml")
    s, agent = make_session(tmp_path)
    s.switch(agent, "venice")
    assert agent.llm.config.api_key == KEY and agent.llm.config.model == "big-model"
    assert KEY not in repr(agent.llm.config) and KEY not in repr(agent.brain)
    agent.audit.log("probe")
    assert KEY not in (tmp_path / "audit.jsonl").read_text()


def test_a_brain_whose_key_is_missing_cannot_be_chosen(tmp_path) -> None:
    made = []
    s, agent = make_session(tmp_path, llm_factory=lambda brain: made.append(brain.name) or FakeLLM(text("hi")))
    with pytest.raises(BrainError) as info:
        s.switch(agent, "venice")
    assert info.value.code == "no_key" and "/brain key provider" in str(info.value)
    assert agent.brain.name == "main" and made == ["main"]


def test_a_brain_without_a_key_sends_none(tmp_path) -> None:
    s, agent = make_session(tmp_path)
    assert agent.llm.config.api_key is None


# --- the model client ------------------------------------------------------------------------


class _Provider(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_POST(self) -> None:
        self.server.seen.append((self.path, self.headers.get("Authorization")))  # type: ignore[attr-defined]
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        target = self.server.redirect_to  # type: ignore[attr-defined]
        if target:
            self.send_response(307)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = json.dumps({
            "id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }).encode()  # fmt: skip
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def provider():
    servers = []

    def start(redirect_to: str | None = None) -> HTTPServer:
        server = HTTPServer(("127.0.0.1", 0), _Provider)
        server.seen, server.redirect_to = [], redirect_to  # type: ignore[attr-defined]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server

    yield start
    for server in servers:
        server.shutdown()


def url_of(server: HTTPServer) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}/v1"


def test_the_client_sends_the_key_as_a_bearer_token(provider) -> None:
    server = provider()
    reply = LocalLLM(LLMConfig(base_url=url_of(server), model="m", timeout_s=5, api_key=KEY)).chat([{"role": "user", "content": "hi"}])
    assert reply.content == "ok"
    assert server.seen == [("/v1/chat/completions", f"Bearer {KEY}")]


def test_the_client_does_not_follow_a_redirect_to_somewhere_else(provider) -> None:
    elsewhere = provider()
    server = provider(redirect_to=url_of(elsewhere) + "/chat/completions")
    with pytest.raises(LLMError) as info:
        LocalLLM(LLMConfig(base_url=url_of(server), model="m", timeout_s=5, api_key=KEY)).chat([{"role": "user", "content": "hi"}])
    assert elsewhere.seen == []  # neither the key nor the conversation went there
    assert KEY not in str(info.value)


# --- /brain key in the terminal --------------------------------------------------------------


def run_cli(s: Session, lines: list[str], secrets: list[str]) -> str:
    queue, hidden = list(lines), list(secrets)

    def fake_input(prompt: str = "") -> str:
        if not queue:
            raise EOFError
        return queue.pop(0)

    def fake_secret(prompt: str = "") -> str:
        if not hidden:
            raise EOFError
        return hidden.pop(0)

    out = io.StringIO()
    main([], agent_factory=s.agent, input_fn=fake_input, secret_fn=fake_secret, stdout=out, stderr=out)
    return out.getvalue()


def cli_session(tmp_path: Path) -> Session:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return Session(policy=Policy.default(home=home, etc=tmp_path / "etc"), audit=AuditLog(tmp_path / "audit.jsonl"),
                   brains=brains(tmp_path), context=Context(), keys_path=tmp_path / "keys.toml",
                   llm_factory=lambda brain: FakeLLM(text(f"hello from {brain.name}")))  # fmt: skip


def test_brain_key_stores_the_key_without_showing_or_logging_it(tmp_path) -> None:
    s = cli_session(tmp_path)
    out = run_cli(s, ["/brain", "/brain key provider", "/brain", "/brain venice", "y", "hi"], [KEY])
    assert read_key("provider", tmp_path / "keys.toml") == KEY
    assert KEY not in out and KEY not in (tmp_path / "audit.jsonl").read_text()
    assert "key: provider (missing" in out and "key: provider (stored, NOT sealed: in a plain file)" in out  # no sealing in tests
    assert "kiri> hello from venice" in out
    events = [json.loads(line) for line in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert [(e["key"], e["ok"]) for e in events if e["event"] == "brain_key"] == [("provider", True)]


@pytest.mark.parametrize("line, secrets", [("/brain key provider", [""]), ("/brain key provider", []),
                                           ("/brain key provider", ["short"]), ("/brain key Bad!", [KEY]), ("/brain key", [KEY])])  # fmt: skip
def test_brain_key_saves_nothing_when_cancelled_or_wrong(tmp_path, line: str, secrets: list[str]) -> None:
    s = cli_session(tmp_path)
    out = run_cli(s, [line], secrets)
    assert not (tmp_path / "keys.toml").exists()
    assert "nothing was saved" in out.lower() or "usage" in out.lower()
    assert KEY not in out


def test_a_key_typed_as_a_command_argument_is_refused(tmp_path) -> None:
    s = cli_session(tmp_path)
    out = run_cli(s, [f"/brain key provider {KEY}"], [])
    assert not (tmp_path / "keys.toml").exists() and "usage" in out.lower()


def test_a_brain_cannot_be_called_key(tmp_path) -> None:
    with pytest.raises(BrainError):
        brains(tmp_path, BRAINS + '\n[brains.key]\nkind = "claude-code"\n')


def test_help_and_guide_explain_keys() -> None:
    from kiri_core import guide
    from kiri_core.__main__ import HELP

    assert "/brain key" in HELP
    section = guide.topics()["brains"]
    assert "/brain key" in section and "keys.toml" in section and "https" in section


def test_the_keys_file_is_owned_by_the_user(tmp_path) -> None:
    path = tmp_path / "keys.toml"
    save_key("provider", KEY, path)
    assert path.stat().st_uid == os.geteuid()


# --- the evaluation can be pointed at a brain ---------------------------------------------------


def test_the_evaluation_can_use_a_named_brain_with_its_key(tmp_path, monkeypatch) -> None:
    from kiri_core import evaluation

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "kiri").mkdir()
    (tmp_path / "kiri/brains.toml").write_text(BRAINS)
    save_key("provider", KEY)
    llm, model = evaluation._make_llm("venice")
    assert (llm.config.base_url, llm.config.api_key, model) == ("https://api.example.org/v1", KEY, "big-model")


@pytest.mark.parametrize("name", ["ghost", "venice"])  # unknown; known but its key is not stored
def test_the_evaluation_stops_cleanly_on_a_brain_it_cannot_use(tmp_path, monkeypatch, capsys, name: str) -> None:
    from kiri_core import evaluation

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "kiri").mkdir()
    (tmp_path / "kiri/brains.toml").write_text(BRAINS)
    assert evaluation.main(["--brain", name]) == 2
    assert "[error]" in capsys.readouterr().err
