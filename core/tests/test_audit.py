"""Tests for the audit log (phase 1, step 4): principle 8 in docs/PRINCIPLES.md."""

from __future__ import annotations

import json
import contextlib
import os
import signal
import stat
from pathlib import Path

import pytest

from abel_core.audit import MAX_FIELD_CHARS, AuditError, AuditLog, default_audit_path, new_request_id
from abel_core.permissions import Policy
from abel_core.tools import ToolError, ToolRegistry
from abel_core.tools.files import ReadFile


@pytest.fixture
def log_path(tmp_path: Path) -> Path:
    return tmp_path / "state/abel/audit.jsonl"


@pytest.fixture
def audit(log_path: Path) -> AuditLog:
    return AuditLog(log_path)


def records(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    (home / "Documents/notes.md").write_text("SECRET-CONTENT of a normal file\n")
    (home / ".ssh").mkdir()
    (home / ".ssh/id_ed25519").write_text("KEY")
    return home


@pytest.fixture
def registry(home: Path, tmp_path: Path) -> ToolRegistry:
    reg = ToolRegistry()
    reg.register(ReadFile(Policy.default(home=home, etc=tmp_path / "etc")))
    return reg


# --- the file ------------------------------------------------------------------------


def test_writes_one_json_object_per_line(audit: AuditLog, log_path: Path) -> None:
    audit.log("request", request_id="r1", text="hello")
    audit.log("reply", request_id="r1", chars=5)
    [first, second] = records(log_path)
    assert first["event"] == "request"
    assert first["request_id"] == "r1"
    assert first["chars"] == 5 and "text" not in first
    assert first["ts"].endswith("+00:00")  # UTC, ISO 8601
    assert second["event"] == "reply"


def test_creates_a_private_folder_and_file(audit: AuditLog, log_path: Path) -> None:
    audit.log("request", text="x")
    assert stat.S_IMODE(log_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600


def test_tightens_an_existing_world_readable_file(log_path: Path) -> None:
    log_path.parent.mkdir(parents=True)
    log_path.write_text("")
    log_path.chmod(0o644)
    AuditLog(log_path).log("request", text="x")
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600


def test_refuses_a_symlinked_log_file(log_path: Path, tmp_path: Path) -> None:
    # Someone points the log at another file to overwrite it or to read the log elsewhere.
    log_path.parent.mkdir(parents=True)
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me\n")
    log_path.symlink_to(victim)
    with pytest.raises(AuditError):
        AuditLog(log_path).log("request", text="x")
    assert victim.read_text() == "keep me\n"


@contextlib.contextmanager
def fails_after(seconds: int):
    def hung(signum, frame):
        raise AssertionError(f"still blocked after {seconds} s")

    previous = signal.signal(signal.SIGALRM, hung)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_a_fifo_in_place_of_the_log_does_not_hang_the_core(log_path: Path) -> None:
    # Opening a FIFO for writing blocks until someone reads it: the core would freeze.
    log_path.parent.mkdir(parents=True)
    os.mkfifo(log_path)
    with fails_after(5), pytest.raises(AuditError):
        AuditLog(log_path).log("request", text="x")


def test_a_fifo_with_a_reader_is_still_refused(log_path: Path) -> None:
    # With a reader attached the open succeeds; the log must still refuse a non-file.
    log_path.parent.mkdir(parents=True)
    os.mkfifo(log_path)
    reader = os.open(log_path, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with fails_after(5), pytest.raises(AuditError):
            AuditLog(log_path).log("request", text="x")
    finally:
        os.close(reader)


def test_write_failure_raises(tmp_path: Path) -> None:
    folder_not_file = tmp_path / "audit.jsonl"
    folder_not_file.mkdir()
    with pytest.raises(AuditError):
        AuditLog(folder_not_file).log("request", text="x")


def test_newlines_in_values_cannot_forge_records(audit: AuditLog, log_path: Path) -> None:
    sneaky = 'hi\n{"event": "tool_call", "outcome": "ok"}'
    audit.log("request", text=sneaky)
    assert len(log_path.read_text().splitlines()) == 1
    assert sneaky not in log_path.read_text()


def test_long_values_are_cut(audit: AuditLog, log_path: Path) -> None:
    audit.log("request", text="a" * (MAX_FIELD_CHARS * 3), nested={"list": ["b" * (MAX_FIELD_CHARS * 2)]})
    rec = records(log_path)[0]
    assert rec["chars"] == MAX_FIELD_CHARS * 3
    assert "text" not in rec
    assert len(rec["nested"]["list"][0]) <= MAX_FIELD_CHARS + 20


def test_paths_and_other_objects_are_written_as_text(audit: AuditLog, log_path: Path) -> None:
    audit.log("request", path=Path("/etc/fstab"))
    assert records(log_path)[0]["path"] == "/etc/fstab"


def test_two_writers_append_to_the_same_file(log_path: Path) -> None:
    AuditLog(log_path).log("request", text="one")
    AuditLog(log_path).log("request", text="two")
    assert [r["chars"] for r in records(log_path)] == [3, 3]


def test_request_ids_are_unique() -> None:
    assert len({new_request_id() for _ in range(100)}) == 100


# --- default location ----------------------------------------------------------------


def test_default_path_follows_xdg_state_home(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert default_audit_path(home=tmp_path / "home") == tmp_path / "xdg/abel/audit.jsonl"


def test_default_path_ignores_a_relative_xdg_state_home(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", "relative/dir")
    assert default_audit_path(home=tmp_path / "home") == tmp_path / "home/.local/state/abel/audit.jsonl"


def test_default_path_is_out_of_reach_of_the_file_tools(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    home = tmp_path / "home"
    home.mkdir()
    policy = Policy.default(home=home, etc=tmp_path / "etc")
    assert not policy.is_readable(default_audit_path(home=home))


# --- higher-level events -------------------------------------------------------------


def test_request_event(audit: AuditLog, log_path: Path) -> None:
    audit.request("r1", "where is my hyprland config?")
    assert records(log_path)[0] == {
        **records(log_path)[0],
        "event": "request",
        "request_id": "r1",
        "chars": len("where is my hyprland config?"),
    }


def test_reply_records_the_length_not_the_text(audit: AuditLog, log_path: Path) -> None:
    # A reply can quote a file the model just read, so the text itself is not logged.
    audit.reply("r1", "Your key is SECRET-CONTENT")
    rec = records(log_path)[0]
    assert rec["chars"] == len("Your key is SECRET-CONTENT")
    assert "SECRET-CONTENT" not in log_path.read_text()


def test_model_call_event(audit: AuditLog, log_path: Path) -> None:
    audit.model_call("r1", model="inkling", duration_ms=1234, finish_reason="tool_calls",
                     prompt_tokens=100, completion_tokens=20)
    rec = records(log_path)[0]
    assert rec["event"] == "model_call"
    assert rec["model"] == "inkling"
    assert rec["prompt_tokens"] == 100


def test_error_event(audit: AuditLog, log_path: Path) -> None:
    audit.error("r1", "llm_unavailable", "The model server is not running")
    assert records(log_path)[0]["code"] == "llm_unavailable"


# --- call_tool: every tool call is logged, whatever happens ---------------------------


def test_successful_call_logs_the_summary_but_never_the_content(audit, registry, log_path) -> None:
    result = audit.call_tool(registry, "r1", "read_file", '{"path": "~/Documents/notes.md"}')
    assert "SECRET-CONTENT" in result.data["content"]  # the model gets it...
    text = log_path.read_text()
    assert "SECRET-CONTENT" not in text  # ...the log does not
    rec = records(log_path)[0]
    assert rec["event"] == "tool_call"
    assert rec["request_id"] == "r1"
    assert rec["tool"] == "read_file"
    assert rec["level"] == "read"
    assert "arguments" not in rec
    assert rec["outcome"] == "ok"
    assert rec["summary"] == {k: v for k, v in result.audit.items() if isinstance(v, (int, float))}
    assert isinstance(rec["duration_ms"], int) and rec["duration_ms"] >= 0


def test_denied_call_is_logged_and_re_raised(audit, registry, log_path) -> None:
    with pytest.raises(ToolError):
        audit.call_tool(registry, "r1", "read_file", {"path": "~/.ssh/id_ed25519"})
    rec = records(log_path)[0]
    assert rec["outcome"] == "error"
    assert rec["error_code"] == "denied_path"
    assert "arguments" not in rec


def test_invalid_arguments_are_logged(audit, registry, log_path) -> None:
    with pytest.raises(ToolError):
        audit.call_tool(registry, "r1", "read_file", '{"path": "~/x", "shell": "rm -rf ~"}')
    rec = records(log_path)[0]
    assert rec["error_code"] == "invalid_arguments"
    assert "arguments" not in rec


def test_unparseable_arguments_are_omitted(audit, registry, log_path) -> None:
    with pytest.raises(ToolError):
        audit.call_tool(registry, "r1", "read_file", "not json {")
    rec = records(log_path)[0]
    assert "arguments" not in rec
    assert rec["error_code"] == "invalid_arguments"


def test_unknown_tool_is_logged(audit, registry, log_path) -> None:
    with pytest.raises(ToolError):
        audit.call_tool(registry, "r1", "delete_file", '{"path": "~/.bashrc"}')
    rec = records(log_path)[0]
    assert rec["tool"] == "delete_file"
    assert rec["level"] is None
    assert rec["error_code"] == "unknown_tool"


def test_a_crashing_tool_is_logged_and_re_raised(audit, registry, log_path, monkeypatch) -> None:
    def boom(self, params):
        raise RuntimeError("bug in the tool")

    monkeypatch.setattr(ReadFile, "run", boom)
    with pytest.raises(RuntimeError):
        audit.call_tool(registry, "r1", "read_file", {"path": "~/Documents/notes.md"})
    rec = records(log_path)[0]
    assert rec["outcome"] == "crash"
    assert rec["error_code"] == "RuntimeError"


def test_tool_does_not_run_if_the_audit_log_cannot_be_written(registry, tmp_path, monkeypatch) -> None:
    ran = []
    monkeypatch.setattr(ReadFile, "run", lambda self, params: ran.append(1))
    broken = tmp_path / "audit-dir"
    broken.mkdir()
    with pytest.raises(AuditError):
        AuditLog(broken).call_tool(registry, "r1", "read_file", {"path": "~/Documents/notes.md"})
    assert ran == []


@pytest.mark.parametrize("extra", [
    {"path": "/tmp/private"}, {"branch": "topic"}, {"prompt": "private"}, {"details": "private"},
    {"error": "exception"}, {"summary": {"tool": "private"}}, {"kind": "tool_call"},
    {"kind": "decision", "asked": 1, "granted": True}, {"kind": "usage", "cents": -1},
    {"role": "other"}, {"operation": "other"}, {"at": False}, {"run_id": "a" * 64},
    {"effect_id": "external"}, {"unknown": 1}, {"outcome": "unknown"},
])
def test_run_export_is_an_allowlist(audit, log_path, extra):
    from uuid import uuid4
    from abel_core.audit import audit_run_event

    event = dict(kind="intent", run_id=uuid4(), event_id=uuid4(), role="worker", operation="turn", at=5)
    with pytest.raises(AuditError):
        audit_run_event(audit, **(event | extra))
    assert not log_path.exists()
    audit_run_event(audit, **event)
    audit_run_event(audit, **event)
    assert len(records(log_path)) == 1
    with pytest.raises(AuditError):
        audit_run_event(audit, **(event | {"at": 6}))
    assert len(records(log_path)) == 1


@pytest.mark.parametrize("fault", [
    "empty", "wrong_event", "timestamp", "extra", "type", "missing", "uuid", "duplicate_key",
    "duplicate_id", "torn", "encoding",
])
def test_run_replay_validates_records_after_the_match(audit, log_path, fault):
    from uuid import uuid4
    from abel_core.audit import audit_run_event

    event = dict(kind="decision", run_id=uuid4(), event_id=uuid4(), role="worker", operation="start",
                 at=5, asked=True, granted=False)
    audit_run_event(audit, **event)
    original, = records(log_path)
    other = dict(original, event_id=str(uuid4()))
    bad = {
        "empty": {},
        "wrong_event": dict(other, event="legacy"),
        "timestamp": dict(other, ts="2026-02-31T12:00:00.000+00:00"),
        "extra": dict(other, details="private"),
        "type": dict(other, granted=0),
        "missing": {k: v for k, v in other.items() if k != "effect_id"},
        "uuid": dict(other, run_id="external"),
        "duplicate_id": original,
    }.get(fault, other)
    line = json.dumps(bad).encode()
    if fault == "duplicate_key":
        line = b'{"asked":false,' + line[1:]
    if fault == "encoding":
        line = b'\xff'
    with log_path.open("ab") as stream:
        stream.write(line if fault == "torn" else line + b"\n")
    evidence = log_path.read_bytes()
    with pytest.raises(AuditError):
        audit_run_event(audit, **event)
    assert log_path.read_bytes() == evidence
