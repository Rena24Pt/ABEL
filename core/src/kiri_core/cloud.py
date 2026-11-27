"""Cloud brain: run a task on a cloud agent, boxed in.

``CloudBackend`` is the small interface (a ``CloudRequest`` in, a ``CloudResult`` out), so
other providers can be added later. ``ClaudeCodeBackend`` is the first: Claude Code in
headless mode (``claude -p``), using the user's own login.

How Claude Code is boxed in (each point was checked against the real CLI: see the phase 2
step 0 probe in docs/DECISIONS.md):

- ``--safe-mode`` and ``--strict-mcp-config``: none of the user's hooks, plugins, skills,
  CLAUDE.md, MCP servers or claude.ai connector tools are loaded. Without safe mode they
  all are, even when ``--tools`` is set.
- ``--tools Read,Grep,Glob`` (read-only mode) and ``--permission-prompts none``: nothing
  else exists for it, and anything that would ask for permission is denied.
- It runs in its own empty folder; the folders the user approved are added with
  ``--add-dir``. Reads anywhere else are denied by Claude Code itself.
- Our denylist is passed as ``permissions.deny`` rules, so private files *inside* an
  approved folder stay unreadable (Read, Grep and Glob all honour them).
- The task goes in on stdin: never in the argument list, where other processes could see
  it and a leading ``-`` could be taken for an option.
- An allowlisted environment (HOME, PATH, LANG), a per-request budget, and a wall-clock
  timeout that kills the whole process group.

The result text is the cloud model's own words: like any model output, it is untrusted.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tomllib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from kiri_core.audit import AuditLog, default_audit_path
from kiri_core.outgoing import check_folders, check_task
from kiri_core.permissions import Policy, PolicyError
from kiri_core.tools.base import ToolError

READ_ONLY = "read_only"
WORKSPACE = "workspace"
MODES = (READ_ONLY, WORKSPACE)

READ_ONLY_TOOLS = "Read,Grep,Glob"
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]-]{0,63}$")
_SESSION_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_RULE_UNSAFE = set("()\n\r")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_CURRENCY_SYMBOLS = {"USD": "$", "EUR": "€", "GBP": "£"}
_DEFAULT_BUDGET_PER_REQUEST = 0.50  # in the configured currency
_DEFAULT_BUDGET_PER_DAY = 2.00


class CloudConfigError(PolicyError):
    """The local cloud config file is invalid. Like a bad policy file, it stops the core."""


@dataclass(frozen=True)
class CloudConfig:
    default_model: str | None = None  # None = the backend's own default
    # Budgets are kept in US dollars, the unit Claude Code reports and caps in. The config file
    # and everything shown to the user use ``currency``; ``usd_per_unit`` converts between them.
    budget_per_request_usd: float = _DEFAULT_BUDGET_PER_REQUEST
    budget_per_day_usd: float = _DEFAULT_BUDGET_PER_DAY
    timeout_s: float = 300.0
    workspace: Path | None = None  # where workspace mode may write
    currency: str = "USD"
    usd_per_unit: float = 1.0  # how many US dollars one unit of ``currency`` is worth

    def to_usd(self, amount: float) -> float:
        """An amount in the user's currency, as US dollars."""
        return float(amount) * self.usd_per_unit

    def money(self, usd: float) -> str:
        """A US dollar amount, shown in the user's currency (an estimate: the rate is a setting)."""
        amount = float(usd) / self.usd_per_unit
        digits = 2 if amount == 0 or amount >= 0.01 else 4  # fractions of a cent keep their digits
        symbol = _CURRENCY_SYMBOLS.get(self.currency)
        return f"{symbol}{amount:.{digits}f}" if symbol else f"{self.currency} {amount:.{digits}f}"

    @classmethod
    def load(cls, home: Path | None = None, config_path: Path | None = None) -> CloudConfig:
        """Defaults, overridden by ``$XDG_CONFIG_HOME/kiri/cloud.toml`` if it exists."""
        home = Path(home or Path.home())
        path = Path(config_path) if config_path is not None else _default_config_path(home)
        values: dict[str, Any] = {"workspace": home / "KiriWorkspace"}
        if path.exists():
            try:
                data = tomllib.loads(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
                raise CloudConfigError(f"Cannot read the cloud config {path}: {exc}") from exc
            values.update(_parse_config(data, home, path))
        return cls(**values)


@dataclass(frozen=True)
class CloudRequest:
    task: str
    mode: str = READ_ONLY
    folders: tuple[Path, ...] = ()  # already checked by outgoing.check_folders
    model: str | None = None
    budget_usd: float = 0.50
    resume: str | None = None  # session id of an earlier run to continue


@dataclass(frozen=True)
class CloudResult:
    text: str
    ok: bool
    error_code: str | None = None
    session_id: str | None = None
    cost_usd: float = 0.0  # a client-side estimate, not a bill
    turns: int | None = None
    duration_ms: int | None = None
    denials: int = 0  # tool uses the cloud agent tried and was refused
    model: str | None = None


class CloudBackend(Protocol):
    name: str
    modes: tuple[str, ...]  # the modes this backend can run

    def run(self, request: CloudRequest) -> CloudResult: ...


def deny_rules(policy: Policy) -> list[str]:
    """The permission engine's denylist as Claude Code ``permissions.deny`` rules.

    ``//path`` is an absolute path in Claude Code's rule syntax; ``**/name`` matches a name
    at any depth. Each entry is given as a file and as a folder, since either may exist.
    Paths that cannot be written safely as a rule are left out here and handled by
    ``_unprotectable``.
    """
    rules: list[str] = []
    for path in policy.deny_paths:
        if not _RULE_UNSAFE & set(str(path)):
            rules += [f"Read(/{path})", f"Read(/{path}/**)"]
    for name in policy.deny_names:
        if not _RULE_UNSAFE & set(name):
            rules += [f"Read(**/{name})", f"Read(**/{name}/**)"]
    return list(dict.fromkeys(rules))


class ClaudeCodeBackend:
    name = "claude-code"
    modes = (READ_ONLY,)

    def __init__(
        self,
        policy: Policy,
        config: CloudConfig,
        *,
        binary: Path | str | None = None,
        state_dir: Path | None = None,
    ) -> None:
        self.policy = policy
        self.config = config
        self._binary = binary
        self._state_dir = Path(state_dir) if state_dir is not None else default_audit_path(policy.home).parent

    def run(self, request: CloudRequest) -> CloudResult:
        argv = self._arguments(request)  # validates the request: raises ToolError before anything starts
        binary = self._find_binary()
        if binary is None:
            return CloudResult("Claude Code is not installed (could not find 'claude').", False, "unavailable")
        cwd = self._working_folder()
        env = {
            "HOME": str(self.policy.home),
            "PATH": f"{self.policy.home}/.local/bin:/usr/local/bin:/usr/bin:/bin",
            "LANG": "C.UTF-8",
        }
        try:
            proc = subprocess.Popen(
                [binary, *argv],
                cwd=cwd,
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                start_new_session=True,  # own process group, so the timeout kill gets every child
                close_fds=True,
            )
        except OSError:
            return CloudResult("Claude Code could not be started.", False, "unavailable")
        try:
            stdout, _ = proc.communicate(input=request.task.encode("utf-8"), timeout=self.config.timeout_s)
        except subprocess.TimeoutExpired:
            _kill(proc)
            return CloudResult(
                f"The cloud agent did not finish within {self.config.timeout_s:.0f} s.", False, "timeout"
            )
        return _parse_result(stdout, request, self.config)

    # --- building the call ---------------------------------------------------------

    def _arguments(self, request: CloudRequest) -> list[str]:
        if request.mode == WORKSPACE:
            raise ToolError("mode_unavailable", "Workspace mode is not available yet.")
        if request.mode != READ_ONLY:
            raise ToolError("invalid_arguments", f"Unknown cloud mode {request.mode!r}.")
        model = request.model if request.model is not None else self.config.default_model
        if model is not None and not _MODEL_RE.fullmatch(model):
            raise ToolError("invalid_arguments", "That is not a valid model name.")
        if request.resume is not None and not _SESSION_RE.fullmatch(request.resume):
            raise ToolError("invalid_arguments", "That is not a valid session id.")
        if not (isinstance(request.budget_usd, (int, float)) and request.budget_usd > 0):
            raise ToolError("invalid_arguments", "The budget must be a positive amount.")
        self._unprotectable(request.folders)

        settings = {"permissions": {"deny": deny_rules(self.policy)}}
        argv = [
            "-p",
            "--output-format", "json",
            "--safe-mode",
            "--strict-mcp-config",
            "--permission-prompts", "none",
            "--tools", READ_ONLY_TOOLS,
            "--max-budget-usd", f"{float(request.budget_usd):g}",
            "--settings", json.dumps(settings),
        ]  # fmt: skip
        if model is not None:
            argv += ["--model", model]
        if request.resume is not None:
            argv += ["--resume", request.resume]
        for folder in request.folders:  # absolute paths, so they cannot look like options
            argv += ["--add-dir", str(folder)]
        return argv

    def _unprotectable(self, folders: tuple[Path, ...]) -> None:
        """Refuse when a denied path inside an approved folder cannot be expressed as a deny rule."""
        for denied in self.policy.deny_paths:
            if _RULE_UNSAFE & set(str(denied)) and any(denied.is_relative_to(f) for f in folders):
                raise ToolError(
                    "cannot_protect",
                    "One of those folders contains a private folder I cannot shield from the cloud agent. "
                    "Share a more specific folder.",
                )

    def _working_folder(self) -> Path:
        folder = self._state_dir / "cloud-cwd"
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.chmod(0o700)
        return folder

    def _find_binary(self) -> str | None:
        if self._binary is not None:
            path = str(self._binary)
        else:
            search = f"{self.policy.home}/.local/bin:/usr/local/bin:/usr/bin:/bin"
            path = shutil.which("claude", path=search) or ""
        return path if path and os.path.isfile(path) and os.access(path, os.X_OK) else None


class CloudService:
    """What both routes to the cloud share: the model's ``escalate_to_cloud`` and the user's ``/cloud``.

    ``prepare`` runs every check that needs no user (outgoing check, mode, model name, budget
    against what was already spent today). ``describe`` turns the prepared request into what
    the confirmation shows. ``execute`` runs it, logs a ``cloud_run`` event (cost, session,
    never the answer text) and remembers the session so a follow-up continues it.
    """

    def __init__(self, policy: Policy, config: CloudConfig, backend: CloudBackend, audit: AuditLog) -> None:
        self.policy = policy
        self.config = config
        self.backend = backend
        self.audit = audit
        self.last_session: str | None = None

    def prepare(
        self,
        task: str,
        *,
        mode: str | None = None,
        folders: list[str] | tuple[str, ...] = (),
        model: str | None = None,
        budget_usd: float | None = None,
        new_session: bool = False,
    ) -> CloudRequest:
        text = check_task(task)
        mode = mode or READ_ONLY
        if mode not in MODES:
            raise ToolError("invalid_arguments", f"Unknown cloud mode {mode!r}.")
        if mode not in self.backend.modes:
            raise ToolError("mode_unavailable", f"The cloud mode {mode!r} is not available yet.")
        real_folders = check_folders(self.policy, list(folders))
        model = model if model is not None else self.config.default_model
        if model is not None and not _MODEL_RE.fullmatch(model):
            raise ToolError("invalid_arguments", "That is not a valid model name.")
        budget = self.config.budget_per_request_usd if budget_usd is None else budget_usd
        if isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget <= 0:
            raise ToolError("invalid_arguments", "The budget must be a positive amount.")
        spent, cap, money = self.spent_today(), self.config.budget_per_day_usd, self.config.money
        if spent + budget > cap:
            raise ToolError(
                "budget_exceeded",
                f"That would go over today's cloud budget: {money(spent)} of {money(cap)} is used, "
                f"and this request may use up to {money(budget)}.",
            )
        return CloudRequest(
            task=text,
            mode=mode,
            folders=tuple(real_folders),
            model=model,
            budget_usd=float(budget),
            resume=None if new_session else self.last_session,
        )

    def describe(self, request: CloudRequest, reason: str | None = None) -> tuple[str, list[tuple[str, str]]]:
        folders = ", ".join(self._short(f) for f in request.folders) or "no folders (only the task text)"
        spent, cap, money = self.spent_today(), self.config.budget_per_day_usd, self.config.money
        details = [("Task", request.task)]
        if reason:
            details.append(("Why", reason))
        details += [
            ("Mode", "read-only (it can read the folders below and change nothing)"),
            ("May read", folders),
            ("Model", request.model or "the cloud agent's default"),
            ("Budget", f"up to {money(request.budget_usd)} for this request "
                       f"(today: {money(spent)} of {money(cap)} used; estimates)"),
            ("Conversation", "continues the earlier cloud conversation" if request.resume else "new"),
            ("Note", "this leaves your machine and uses your cloud account"),
        ]
        return "Send this task to the cloud?", details

    def execute(self, request: CloudRequest, request_id: str | None = None) -> CloudResult:
        result = self.backend.run(request)
        self.audit.log(
            "cloud_run",
            request_id=request_id,
            backend=self.backend.name,
            mode=request.mode,
            model=result.model or request.model,
            folders=[str(f) for f in request.folders],
            resumed=request.resume is not None,
            budget_usd=request.budget_usd,
            ok=result.ok,
            error_code=result.error_code,
            session_id=result.session_id,
            cost_usd=result.cost_usd,
            turns=result.turns,
            duration_ms=result.duration_ms,
            denials=result.denials,
            answer_chars=len(result.text),
        )
        if result.ok and result.session_id:
            self.last_session = result.session_id
        return result

    def spent_today(self) -> float:
        """Estimated cloud spend since local midnight, from the audit log's ``cloud_run`` events."""
        today = datetime.now().astimezone().date()
        total = 0.0
        for event in self.audit.read():
            if event.get("event") != "cloud_run":
                continue
            try:
                when = datetime.fromisoformat(str(event.get("ts"))).astimezone().date()
                cost = float(event.get("cost_usd") or 0.0)
            except (TypeError, ValueError):
                continue
            if when == today:
                total += cost
        return total

    def forget(self) -> None:
        """Start the next cloud request as a new conversation."""
        self.last_session = None

    def _short(self, path: Path) -> str:
        return f"~/{path.relative_to(self.policy.home)}" if path.is_relative_to(self.policy.home) else str(path)


# --- helpers -------------------------------------------------------------------------


def _parse_result(stdout: bytes, request: CloudRequest, config: CloudConfig) -> CloudResult:
    bad = CloudResult("The cloud agent returned something I could not read.", False, "bad_output")
    if len(stdout) > MAX_OUTPUT_BYTES:
        return bad
    try:
        data = json.loads(stdout.decode("utf-8", errors="replace"))
    except ValueError:
        return bad
    if not isinstance(data, dict) or data.get("type") != "result":
        return bad

    text = data.get("result") if isinstance(data.get("result"), str) else ""
    usage = data.get("modelUsage")
    common = {
        "session_id": data.get("session_id") if isinstance(data.get("session_id"), str) else None,
        "cost_usd": float(data.get("total_cost_usd") or 0.0),
        "turns": data.get("num_turns") if isinstance(data.get("num_turns"), int) else None,
        "duration_ms": data.get("duration_ms") if isinstance(data.get("duration_ms"), int) else None,
        "denials": len(data.get("permission_denials") or []),
        "model": next(iter(usage), None) if isinstance(usage, dict) else None,
    }
    if data.get("subtype") == "error_max_budget_usd":
        message = f"The cloud agent stopped: it reached this request's budget ({config.money(request.budget_usd)})."
        return CloudResult(message, False, "budget_exhausted", **common)
    if data.get("is_error") or data.get("subtype") != "success":
        return CloudResult(text or "The cloud agent reported an error.", False, "cloud_error", **common)
    return CloudResult(text, True, None, **common)


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.communicate()


def _default_config_path(home: Path) -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg) if os.path.isabs(xdg) else home / ".config"
    return base / "kiri" / "cloud.toml"


def _parse_config(data: dict, home: Path, path: Path) -> dict[str, Any]:
    def fail(why: str) -> CloudConfigError:
        return CloudConfigError(f"Invalid cloud config {path}: {why}")

    if set(data) - {"cloud"}:
        raise fail(f"unknown section(s) {sorted(set(data) - {'cloud'})}; only [cloud] is supported")
    cloud = data.get("cloud", {})
    if not isinstance(cloud, dict):
        raise fail("[cloud] must be a table")
    known = {"default_model", "budget_per_request", "budget_per_day", "timeout_s", "workspace",
             "currency", "usd_per_unit"}  # fmt: skip
    if set(cloud) - known:
        raise fail(f"unknown key(s) {sorted(set(cloud) - known)} in [cloud]")

    def positive(key: str, default: float | None = None) -> float | None:
        if key not in cloud:
            return default
        value = cloud[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
            raise fail(f"{key} must be a positive number")
        return float(value)

    out: dict[str, Any] = {}
    currency = cloud.get("currency", "USD")
    if not isinstance(currency, str) or not _CURRENCY_RE.fullmatch(currency):
        raise fail("currency must be a three-letter code such as 'EUR'")
    rate = positive("usd_per_unit")
    if currency == "USD":
        if rate is not None:
            raise fail("usd_per_unit is only for a currency other than USD")
        rate = 1.0
    elif rate is None:
        raise fail(f"currency = {currency!r} needs usd_per_unit (how many US dollars one {currency} is worth)")
    out["currency"], out["usd_per_unit"] = currency, rate

    # Budgets are written in the user's currency and kept in dollars.
    per_request = positive("budget_per_request", _DEFAULT_BUDGET_PER_REQUEST)
    per_day = positive("budget_per_day", _DEFAULT_BUDGET_PER_DAY)
    if per_request > per_day:
        raise fail("budget_per_request cannot be larger than budget_per_day")
    out["budget_per_request_usd"], out["budget_per_day_usd"] = per_request * rate, per_day * rate
    timeout = positive("timeout_s")
    if timeout is not None:
        out["timeout_s"] = timeout
    if "default_model" in cloud:
        model = cloud["default_model"]
        if not isinstance(model, str) or not _MODEL_RE.fullmatch(model):
            raise fail("default_model is not a valid model name")
        out["default_model"] = model
    if "workspace" in cloud:
        workspace = cloud["workspace"]
        if not isinstance(workspace, str) or not (workspace.startswith("~/") or os.path.isabs(workspace)):
            raise fail("workspace must start with '/' or '~/'")
        out["workspace"] = home / workspace[2:] if workspace.startswith("~/") else Path(workspace)
    return out
