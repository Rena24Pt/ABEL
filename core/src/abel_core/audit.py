"""Audit log: a JSON Lines record of what ABEL was asked and what it actually did.

Principle 8 in docs/PRINCIPLES.md. What the model *says* it did is not evidence (see the step 0
probe in docs/DECISIONS.md); this file is. One JSON object per line:

    {"ts": "2026-11-27T21:04:05.123+00:00", "event": "tool_call", "request_id": "...", ...}

Rules:
- **Private:** ``$XDG_STATE_HOME/abel/audit.jsonl`` (default ``~/.local/state``), folder
  mode 700, file mode 600 (tightened if it was looser). The file tools cannot read it:
  the folder is on the built-in denylist.
- **No redirection:** opened with ``O_NOFOLLOW``, so a symlink planted in place of the log
  cannot make us append to another file; ``O_NONBLOCK`` plus a regular-file check, so a FIFO
  planted there cannot freeze the core.
- **No forged lines:** JSON escapes newlines, so one event is always exactly one line.
- **No file contents:** tool calls record the tool's ``audit`` numeric summary (counts,
  sizes), never its ``data``; replies record their length only, because a reply can
  quote a file the model just read. Long values are cut.
- **Fail closed:** if the log cannot be written, ``AuditError`` is raised, and
  ``call_tool`` checks this *before* running the tool, so nothing runs unlogged.

Each event opens and closes the file: simple, and two processes appending at once is
safe because every line is a single ``O_APPEND`` write. No rotation yet (phase 1).
"""

from __future__ import annotations

import json
import os
import stat
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import UUID4, BaseModel, ConfigDict, Field, TypeAdapter

from abel_core.outgoing import find_secrets
from abel_core.tools.base import Confirmer, ConfirmRequest, ToolError, ToolRegistry, ToolResult

MAX_FIELD_CHARS = 2000
_CUT_MARK = "…[cut]"


class AuditError(RuntimeError):
    """The audit log cannot be written. The core must not act without it."""


def default_audit_path(home: Path | None = None) -> Path:
    xdg = os.environ.get("XDG_STATE_HOME", "")
    base = Path(xdg) if os.path.isabs(xdg) else Path(home or Path.home()) / ".local/state"  # XDG: ignore relative
    return base / "abel" / "audit.jsonl"


def new_request_id() -> str:
    return uuid.uuid4().hex


class AuditLog:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_audit_path()

    # --- events --------------------------------------------------------------------

    def log(self, event: str, **fields: Any) -> None:
        # Strip content before truncation, including refused calls and error events.
        if "text" in fields:
            fields["chars"] = len(str(fields.pop("text")))
        for key in ("arguments", "details", "message", "task", "prompt"):
            fields.pop(key, None)
        if event == "confirm_request":
            fields.pop("summary", None)
        if event == "tool_call" and isinstance(fields.get("summary"), dict):
            fields["summary"] = {k: v for k, v in fields["summary"].items() if isinstance(v, (int, float, bool))}
        record = {"ts": datetime.now(UTC).isoformat(timespec="milliseconds"), "event": event, **fields}
        line = json.dumps(_clean(record), ensure_ascii=False, separators=(",", ":")) + "\n"
        fd = self._open()
        try:
            data = line.encode("utf-8")
            while data:
                written = os.write(fd, data)
                data = data[written:]
        except OSError as exc:
            raise AuditError(f"Cannot write the audit log {self.path}: {exc.strerror}") from exc
        finally:
            os.close(fd)

    def newest(self, limit: int, kinds: frozenset[str] | None = None, max_bytes: int = 2_000_000) -> list[dict[str, Any]]:
        """The newest events first, at most ``limit`` of them, of these kinds only. Reads no more
        than the last ``max_bytes`` of the file, so a log of any size answers at once."""
        try:
            with open(self.path, "rb") as f:
                size = f.seek(0, os.SEEK_END)
                f.seek(max(size - max_bytes, 0))
                data = f.read(max_bytes)
        except OSError:
            return []
        lines = data.split(b"\n")
        if size > max_bytes:
            lines = lines[1:]  # the first line is cut somewhere in its middle
        found: list[dict[str, Any]] = []
        for line in reversed(lines):
            if len(found) >= limit:
                break
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):  # not JSON, or nested absurdly deep
                continue
            if isinstance(event, dict) and (kinds is None or event.get("event") in kinds):
                found.append(event)
        return found

    def read(self) -> Iterator[dict[str, Any]]:
        """Yield the log's events, oldest first. Lines that are not valid JSON objects are skipped."""
        try:
            with open(self.path, encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict):
                        yield event
        except FileNotFoundError:
            return

    def request(self, request_id: str, text: str, source: str = "terminal") -> None:
        self.log("request", request_id=request_id, source=source, text=text)

    def reply(self, request_id: str, text: str) -> None:
        self.log("reply", request_id=request_id, chars=len(text))

    def model_call(self, request_id: str, **fields: Any) -> None:
        self.log("model_call", request_id=request_id, **fields)

    def error(self, request_id: str | None, code: str, message: str) -> None:
        self.log("error", request_id=request_id, code=code, message=message)

    def call_tool(
        self,
        registry: ToolRegistry,
        request_id: str,
        name: str,
        arguments: str | dict[str, Any],
        confirm: Confirmer | None = None,
        unasked: bool = False,
    ) -> ToolResult:
        """Run a tool through the registry and log the outcome, whatever it is.

        A confirmation, if the tool needs one, is logged too: the action and number of fields
        (``confirm_request``) and what they answered (``confirm_response``).
        """
        os.close(self._open())  # fail before the tool runs, not after
        level = registry.level_of(name)
        base = {
            "request_id": request_id,
            "tool": name,
            "level": level.value if level else None,
            "argument_count": len(arguments) if isinstance(arguments, dict) else None,
        }
        start = time.monotonic()

        def elapsed_ms() -> int:
            return int((time.monotonic() - start) * 1000)

        try:
            audited = _AuditedConfirmer(self, request_id, confirm) if confirm is not None else None
            result = registry.call(name, arguments, confirm=audited, unasked=unasked)
        except ToolError as exc:
            self.log("tool_call", **base, outcome="error", error_code=exc.code, message=str(exc),
                     duration_ms=elapsed_ms())  # fmt: skip
            raise
        except Exception as exc:
            self.log("tool_call", **base, outcome="crash", error_code=type(exc).__name__, duration_ms=elapsed_ms())
            raise
        asked = {"asked": result.asked} if level is not None and level.value != "read" else {}
        self.log("tool_call", **base, outcome="ok", summary=result.audit, duration_ms=elapsed_ms(), **asked)
        return result

    # --- file ----------------------------------------------------------------------

    def _open(self) -> int:
        folder = self.path.parent
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            if stat.S_IMODE(folder.stat().st_mode) & 0o077:
                folder.chmod(0o700)
            # O_NONBLOCK: a FIFO planted in place of the log fails at once (ENXIO) instead of
            # blocking until someone reads it; the regular-file check below rejects it otherwise.
            flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
            fd = os.open(self.path, flags, 0o600)
        except OSError as exc:
            raise AuditError(f"Cannot open the audit log {self.path}: {exc.strerror}") from exc
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise AuditError(f"The audit log {self.path} is not a regular file")
            if stat.S_IMODE(st.st_mode) & 0o077:
                os.fchmod(fd, 0o600)
        except BaseException:
            os.close(fd)
            raise
        return fd


class _AuditedConfirmer:
    """Wraps a confirmer so that the question and the answer both reach the audit log."""

    def __init__(self, audit: AuditLog, request_id: str, inner: Confirmer) -> None:
        self._audit = audit
        self._request_id = request_id
        self._inner = inner

    def confirm(self, request: ConfirmRequest) -> bool:
        self._audit.log(
            "confirm_request",
            request_id=self._request_id,
            confirm_id=request.id,
            tool=request.action,
            level=request.level.value,
            detail_count=len(request.details),
        )
        start = time.monotonic()
        extra: dict[str, Any] = {}
        try:
            approved = self._inner.confirm(request) is True
        except Exception as exc:  # a broken confirmer is a No, and the log says why
            approved = False
            extra["error"] = type(exc).__name__
        self._audit.log(
            "confirm_response",
            request_id=self._request_id,
            confirm_id=request.id,
            approved=approved,
            duration_ms=int((time.monotonic() - start) * 1000),
            **extra,
        )
        return approved


def _clean(value: Any) -> Any:
    """Make a value JSON-safe and cut long strings, recursively."""
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if value is None or isinstance(value, (bool, int, float)):
        return value
    text = value if isinstance(value, str) else str(value)
    if find_secrets(text):
        return "[redacted]"
    return text if len(text) <= MAX_FIELD_CHARS else text[:MAX_FIELD_CHARS] + _CUT_MARK


# Run exports have a positive schema. Only core-minted UUID objects may cross this
# boundary. In particular neither a provider's IDs nor the private event body do.
class _RunEvent(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    event_id: UUID4
    run_id: UUID4
    effect_id: UUID4 | None = None
    at: int = Field(ge=0, le=253402300799999)
    role: Literal["worker", "reviewer", "cloud", "verifier"]
    operation: Literal["create", "start", "thread", "turn", "launch", "reply", "stop",
                       "cancel", "abandon", "revoke", "recover", "observe", "settle", "review",
                       "protect", "capture", "deliver", "verify", "correct", "disable", "manual",
                       "accept", "reject", "changes"]


class _Intent(_RunEvent):
    kind: Literal["intent", "dispatch"]


class _Decision(_RunEvent):
    kind: Literal["decision"]
    asked: bool
    granted: bool


class _Outcome(_RunEvent):
    kind: Literal["outcome", "reconciliation"]
    outcome: Literal["received", "held", "withdrawn", "interrupted", "completed",
                     "failed", "incomplete", "released", "cancelled", "pending"]
    reason: Literal["submission_uncertain", "expired", "revoked", "stale_connection_epoch",
                    "clock", "overrun", "disconnected", "conflict", "restart", "gap"] | None = None


class _Usage(_RunEvent):
    kind: Literal["usage"]
    cents: int | None = Field(ge=0, le=1_000_000)


_RUN_EVENT = TypeAdapter(Annotated[_Intent | _Decision | _Outcome | _Usage, Field(discriminator="kind")])


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise AuditError("Duplicate Run audit field.")
    return fields


def _persisted_run_event(line: bytes) -> dict:
    """Validate the exact JSON Lines envelope and the same closed payload used for export."""
    if not line.endswith(b"\n"):
        raise AuditError("Incomplete Run audit log.")
    fields = json.loads(line.decode("utf-8"), object_pairs_hook=_unique_fields)
    if not isinstance(fields, dict) or fields.pop("event", None) != "run":
        raise AuditError("Invalid Run audit record.")
    ts = fields.pop("ts", None)
    if (not isinstance(ts, str) or not ts.endswith("+00:00")
            or datetime.fromisoformat(ts).isoformat(timespec="milliseconds") != ts):
        raise AuditError("Invalid Run audit timestamp.")
    # Strict Python validation expects UUID objects. Round-trip to require
    # canonical spelling and all persisted fields, including nullable ones.
    decoded = fields.copy()
    for key in ("run_id", "event_id", "effect_id"):
        if isinstance(decoded.get(key), str):
            decoded[key] = uuid.UUID(decoded[key])
    if _RUN_EVENT.validate_python(decoded).model_dump(mode="json") != fields:
        raise AuditError("Invalid Run audit fields.")
    return fields


def audit_run_event(log: AuditLog, **fields: Any) -> None:
    """The executor serialises retries, including a crash after append but before SQLite commit."""
    try:
        record = _RUN_EVENT.validate_python(fields).model_dump(mode="json")
    except ValueError:
        raise AuditError("Invalid Run audit event.") from None
    try:
        # This is a separate, bounded synthetic log. Fail closed on torn lines,
        # conflicting IDs or overflow. Never read arbitrary legacy logs for replay.
        fd = log._open()
        try:
            info = os.fstat(fd)
            if info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_size > 8 * 1024 * 1024:
                raise AuditError("Unsafe or full Run audit log.")
            read_fd = os.open(log.path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(read_fd, "rb") as stream:
                if not os.path.samestat(info, os.fstat(read_fd)):
                    raise AuditError("Run audit log replaced.")
                seen = set()
                for line in stream:
                    old = _persisted_run_event(line)
                    event_id = old["event_id"]
                    if event_id in seen or (event_id == record["event_id"] and old != record):
                        raise AuditError("Conflicting Run audit event.")
                    seen.add(event_id)
                if record["event_id"] not in seen:
                    log.log("run", **record)
            if not os.path.samestat(info, log.path.lstat()):
                raise AuditError("Run audit log replaced.")
            os.fsync(fd)
            directory = os.open(log.path.parent, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            os.close(fd)
    except (OSError, ValueError, RecursionError):
        raise AuditError("Cannot persist Run audit.") from None
