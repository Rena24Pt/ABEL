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
- **Workspace mode** adds Write, Edit, Bash and the web tools, inside Claude Code's sandbox
  (bubblewrap): its commands see the workspace folder and nothing else of the home folder
  (``denyRead`` on home, ``allowRead`` on the workspace), can write only there, and can
  reach only an allowlist of domains. Write/Edit are limited to the workspace by Claude
  Code itself. It takes no extra folders: ``--add-dir`` folders become writable in the
  sandbox, so sharing one would quietly grant write access.
- An allowlisted environment (HOME, PATH, LANG), a per-request budget, and a wall-clock
  timeout that kills the whole process group.

The result text is the cloud model's own words: like any model output, it is untrusted.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from abel_core import approver, fullmode
from abel_core.audit import AuditLog, default_audit_path
from abel_core.brains import AGENT_KINDS, Brain, Brains
from abel_core.outgoing import check_folders, check_task
from abel_core.permissions import PathDenied, Policy, PolicyError
from abel_core.tools.base import ToolError

READ_ONLY = "read_only"
WORKSPACE = "workspace"
FULL = "full"  # in a real folder of the user's, every risky step approved by them (see fullmode.py)
MODES = (READ_ONLY, WORKSPACE, FULL)
FULL_TIMEOUT_S = 900.0  # a full-mode run ends after this long, whatever it was doing

READ_ONLY_TOOLS = "Read,Grep,Glob"
WORKSPACE_TOOLS = "Read,Grep,Glob,Write,Edit,Bash,WebSearch,WebFetch"
WORKSPACE_AUTO_ALLOWED = "Bash,WebSearch,WebFetch"  # Bash is sandboxed; Write/Edit are covered by acceptEdits
WORKSPACE_NOTE = (
    "You are working in a sandbox. Only the current folder is visible and writable: the rest of the "
    "home folder is hidden, and anything written outside the current folder is discarded. Commands "
    "can reach only a few allowlisted sites (package registries, GitHub). Keep all your work in the "
    "current folder."
)
DEFAULT_ALLOWED_DOMAINS = (
    "pypi.org", "files.pythonhosted.org",
    "crates.io", "static.crates.io", "index.crates.io",
    "registry.npmjs.org",
    "github.com", "raw.githubusercontent.com", "objects.githubusercontent.com",
)  # fmt: skip
_OTHER_DATA_ROOTS = ("/mnt", "/media", "/run/media", "/srv")  # hidden from the sandbox too, when they exist
_DOMAIN_RE = re.compile(r"^(\*\.)?[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)+$")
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
    allowed_domains: tuple[str, ...] = DEFAULT_ALLOWED_DOMAINS  # what workspace-mode commands may reach
    sandbox_allow_read: tuple[Path, ...] = ()  # extra folders the sandbox may read (toolchains, e.g. ~/.cargo)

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
        """Defaults, overridden by ``$XDG_CONFIG_HOME/abel/cloud.toml`` if it exists."""
        home = Path(home or Path.home())
        path = Path(config_path) if config_path is not None else _default_config_path(home)
        values: dict[str, Any] = {"workspace": home / "AbelWorkspace"}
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
    shielded: tuple[Path, ...] = ()  # local-only folders the user did not share: denied for this run
    brain: str | None = None  # the cloud brain profile this request uses, if profiles exist
    timeout_s: float | None = None  # that profile's own time limit, if it has one
    # The user is not asked before this one is sent: it is their own request and the brain's profile
    # says so (ask = "never", or "session" after a first yes). Never true for the model's own proposals.
    preapproved: bool = False
    note: str | None = None  # added to the cloud agent's instructions (how to answer; never the task)
    workdir: Path | None = None  # full mode: the folder it works in (already checked)
    local_only: bool = False  # this brain's profile opens local-only folders to it
    # Full mode: how a step is put to the user, and how it is written down. Set when the run starts.
    ask: Any = field(default=None, compare=False, repr=False)
    log: Any = field(default=None, compare=False, repr=False)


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
    tokens_in: int | None = None  # for an agent that reports tokens, not money
    tokens_out: int | None = None


class CloudBackend(Protocol):
    name: str
    modes: tuple[str, ...]  # the modes this backend can run

    def run(self, request: CloudRequest) -> CloudResult: ...


def _without_git(folder: Path) -> None:
    """Headless writable modes have no private Git mount. Keep them out of checkouts."""
    from abel_core import gitbox, guest
    try:
        if ".git" in folder.parts or (folder.is_dir() and (gitbox.layout(folder) or guest.protect_project(folder))):
            raise ValueError
    except (OSError, ValueError):
        raise ToolError("cannot_protect", "Use a protected desk agent for Git projects, or a separate folder without Git metadata.") from None


def workspace_folder(policy: Policy, config: CloudConfig) -> Path:
    """The workspace folder's real path: inside the home folder, not the home folder, not denied."""
    if config.workspace is None:
        raise ToolError("bad_workspace", "No workspace folder is configured.")
    try:
        real = policy.check_read(config.workspace)
    except PathDenied:
        raise ToolError("bad_workspace", "The configured workspace folder is not an allowed place.") from None
    if real == policy.home or not real.is_relative_to(policy.home):
        raise ToolError("bad_workspace", "The workspace must be a folder inside your home folder.")
    _without_git(real)
    return real


def sandbox_ready() -> bool:
    """Claude Code's sandbox needs bubblewrap and socat on Linux."""
    return all(shutil.which(tool, path="/usr/bin:/bin") for tool in ("bwrap", "socat"))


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
    modes = MODES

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

    def check(self, request: CloudRequest) -> None:
        """Validate a request without starting or creating anything (raises ``ToolError``)."""
        self._arguments(request)

    def run(self, request: CloudRequest) -> CloudResult:
        argv = self._arguments(request)  # validates the request: raises ToolError before anything starts
        binary = self._find_binary()
        if binary is None:
            return CloudResult("Claude Code is not installed (could not find 'claude').", False, "unavailable")
        gate = None
        if request.mode == FULL:
            # The gate answers Claude Code's permission prompts for this run; its address and token
            # reach the helper through a private config file.
            gate = fullmode.Gate(request.workdir, self.policy, request.ask, request.log, local_only=request.local_only)
            try:
                argv = self._arguments(request, gate.mcp_config(sys.executable))
            except Exception:
                gate.close()
                raise
        try:
            return self._run(binary, argv, request)
        finally:
            if gate is not None:
                gate.close()

    def _run(self, binary: str, argv: list[str], request: CloudRequest) -> CloudResult:
        cwd = self._working_folder(request)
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
        timeout = request.timeout_s or self.config.timeout_s
        try:
            stdout, _ = proc.communicate(input=request.task.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(proc)
            return CloudResult(
                f"The cloud agent did not finish within {timeout:.0f} s.", False, "timeout"
            )
        return _parse_result(stdout, request, self.config)

    # --- building the call ---------------------------------------------------------

    def _arguments(self, request: CloudRequest, mcp_config: Path | None = None) -> list[str]:
        if request.mode not in MODES:
            raise ToolError("invalid_arguments", f"Unknown cloud mode {request.mode!r}.")
        model = request.model if request.model is not None else self.config.default_model
        if model is not None and not _MODEL_RE.fullmatch(model):
            raise ToolError("invalid_arguments", "That is not a valid model name.")
        if request.resume is not None and not _SESSION_RE.fullmatch(request.resume):
            raise ToolError("invalid_arguments", "That is not a valid session id.")
        if not (isinstance(request.budget_usd, (int, float)) and request.budget_usd > 0):
            raise ToolError("invalid_arguments", "The budget must be a positive amount.")
        deny = deny_rules(self.policy)
        for path in request.shielded:  # local-only folders inside what was shared
            deny += [f"Read(/{path})", f"Read(/{path}/**)"]
        settings: dict[str, Any] = {"permissions": {"deny": list(dict.fromkeys(deny))}}
        if request.mode == FULL:
            return self._full_arguments(request, settings, model, mcp_config)
        argv = [
            "-p",
            "--output-format", "json",
            "--safe-mode",
            "--strict-mcp-config",
            "--permission-prompts", "none",
            "--max-budget-usd", f"{float(request.budget_usd):g}",
        ]  # fmt: skip
        if request.mode == WORKSPACE:
            settings["sandbox"] = self._sandbox_settings(request)
            argv += [
                "--tools", WORKSPACE_TOOLS,
                "--allowedTools", WORKSPACE_AUTO_ALLOWED,
                "--permission-mode", "acceptEdits",  # edits inside the working folder only
                "--append-system-prompt", WORKSPACE_NOTE,
            ]  # fmt: skip
        else:
            self._unprotectable(request.folders, request.shielded)
            argv += ["--tools", READ_ONLY_TOOLS]
            if request.note:
                argv += ["--append-system-prompt", request.note]
        argv += ["--settings", json.dumps(settings)]
        if model is not None:
            argv += ["--model", model]
        if request.resume is not None:
            argv += ["--resume", request.resume]
        for folder in request.folders:  # read-only mode; absolute paths, so they cannot look like options
            argv += ["--add-dir", str(folder)]
        return argv

    def _full_arguments(self, request: CloudRequest, settings: dict[str, Any], model: str | None, mcp_config: Path | None) -> list[str]:
        """Full mode: restricted (none of the user's own Claude Code setup is loaded), every permission
        prompt handed to ABEL's helper, and Claude Code's sandbox around its commands: the private
        places cannot be read and nothing outside the working folder can be written, whatever is
        approved. (Safe mode cannot be used here: it switches the helper off; checked 2026-11-30.)"""
        if request.workdir is None:
            raise ToolError("bad_workdir", "Full mode needs a folder to work in.")
        if not sandbox_ready():
            raise ToolError("sandbox_unavailable", "Full mode needs the sandbox tools (bubblewrap and socat), and they are not installed.")
        local_only = [] if request.local_only else list(self.policy.local_only_paths)
        closed = list(self.policy.deny_paths) + local_only
        for path in local_only:  # the denylist is in the rules already (deny_rules)
            if not _RULE_UNSAFE & set(str(path)):
                settings["permissions"]["deny"] += [f"Read(/{path})", f"Read(/{path}/**)"]
        settings["permissions"]["deny"] = list(dict.fromkeys(settings["permissions"]["deny"]))
        settings["sandbox"] = {
            "enabled": True,
            "failIfUnavailable": True,  # never fall back to running unsandboxed
            "allowUnsandboxedCommands": False,
            "filesystem": {"denyRead": [str(p) for p in dict.fromkeys(closed) if p.exists()]},
            "network": {"allowedDomains": list(self.config.allowed_domains)},
        }
        argv = [
            "-p",
            "--output-format", "json",
            "--restricted",
            "--strict-mcp-config",
            "--mcp-config", str(mcp_config) if mcp_config is not None else "(set when the run starts)",
            "--permission-prompt-tool", approver.TOOL_NAME,
            "--permission-mode", "default",  # nothing is approved by itself: every prompt goes to the helper
            "--tools", fullmode.FULL_TOOLS,
            "--max-budget-usd", f"{float(request.budget_usd):g}",
            "--append-system-prompt", fullmode.FULL_NOTE,
            "--settings", json.dumps(settings),
        ]  # fmt: skip
        if model is not None:
            argv += ["--model", model]
        if request.resume is not None:
            argv += ["--resume", request.resume]
        return argv

    def _sandbox_settings(self, request: CloudRequest) -> dict[str, Any]:
        if request.folders:
            raise ToolError(
                "invalid_arguments",
                "Workspace mode works only in the workspace folder. Copy what it needs there, "
                "or share folders in read-only mode.",
            )
        if not sandbox_ready():
            raise ToolError("mode_unavailable", "Workspace mode needs the 'bubblewrap' and 'socat' packages.")
        workspace = self._workspace()
        readable = [workspace]
        for extra in self.config.sandbox_allow_read:
            try:
                readable.append(self.policy.check_read(extra))
            except PathDenied as exc:
                raise ToolError(exc.code, f"sandbox_allow_read: {exc}") from None
        hidden = [str(self.policy.home)] + [root for root in _OTHER_DATA_ROOTS if os.path.isdir(root)]
        return {
            "enabled": True,
            "failIfUnavailable": True,  # never fall back to running unsandboxed
            "allowUnsandboxedCommands": False,
            "filesystem": {"denyRead": hidden, "allowRead": [str(p) for p in readable]},
            "network": {"allowedDomains": list(self.config.allowed_domains)},
        }

    def _workspace(self) -> Path:
        return workspace_folder(self.policy, self.config)

    def _unprotectable(self, folders: tuple[Path, ...], shielded: tuple[Path, ...] = ()) -> None:
        """Refuse when a denied or shielded path inside an approved folder cannot be expressed as a deny rule."""
        for denied in (*self.policy.deny_paths, *shielded):
            if _RULE_UNSAFE & set(str(denied)) and any(denied.is_relative_to(f) for f in folders):
                raise ToolError(
                    "cannot_protect",
                    "One of those folders contains a private folder I cannot shield from the cloud agent. "
                    "Share a more specific folder.",
                )

    def _working_folder(self, request: CloudRequest) -> Path:
        """Read-only runs get a private empty folder; workspace runs happen in the workspace; full
        mode works in the folder the user chose."""
        if request.mode == FULL:
            _without_git(request.workdir)
            return request.workdir
        if request.mode == WORKSPACE:
            folder = self._workspace()
            if not folder.exists():
                folder.mkdir(mode=0o700, parents=True)  # created on first use; an existing one keeps its mode
            return folder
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

    def __init__(
        self, policy: Policy, config: CloudConfig, backend: CloudBackend, audit: AuditLog, brains: Brains | None = None,
        others: tuple[CloudBackend, ...] = (),
    ) -> None:  # fmt: skip
        self.brains = brains  # cloud brain profiles (model, modes, budget per brain); None: one unnamed cloud brain
        self.policy = policy
        self.config = config
        self.backend = backend  # Claude Code brains, and requests without a profile
        # The other kinds of cloud agent ("codex"), by the kind a brain's profile names.
        self.backends: dict[str, CloudBackend] = {b.name: b for b in others}
        self.audit = audit
        # One cloud conversation per mode: Claude Code stores sessions per working folder, and the
        # two modes run in different folders.
        self._sessions: dict[str, str] = {}
        self._asked: set[str] = set()  # cloud brains the user said yes to since ABEL started
        # Full mode: how one step of a run is put to the user (a confirmer's ``confirm``). Set by
        # whoever owns the conversation; None: nobody can be asked, so every step is refused.
        self.approver: Any = None

    def prepare(
        self,
        task: str,
        *,
        mode: str | None = None,
        folders: list[str] | tuple[str, ...] = (),
        model: str | None = None,
        budget_usd: float | None = None,
        new_session: bool = False,
        by_user: bool = False,
        brain: str | None = None,
        note: str | None = None,
        workdir: Path | None = None,
    ) -> CloudRequest:
        """``by_user``: the user typed this request (``/cloud``), so they may share local-only folders.

        ``brain``: a cloud brain profile by name; None uses the default one. The profile supplies
        the model, the budget and the modes it may be used for; an explicit ``model`` or
        ``budget_usd`` still wins, because those are the user's choices for this one request.
        """
        text = check_task(task)
        profile = self._profile(brain)
        mode = mode or READ_ONLY
        if mode not in MODES:
            raise ToolError("invalid_arguments", f"Unknown cloud mode {mode!r}.")
        backend = self._backend(profile)
        if mode not in backend.modes:
            raise ToolError("mode_unavailable", f"The cloud mode {mode!r} is not available for this brain.")
        if profile is not None and mode not in profile.modes:
            raise ToolError("mode_not_allowed", f"The brain {profile.name} is not allowed to work in {mode} mode.")
        work = None
        if mode == FULL:
            if not by_user:
                raise ToolError("mode_not_allowed", "Full mode is started by the user only (/cloud --mode full).")
            if folders:
                raise ToolError("invalid_arguments", "Full mode works in your current folder only. Share other folders in read-only mode.")
            try:
                work = fullmode.check_workdir(workdir, self.policy, local_only=profile is not None and profile.local_only)
                _without_git(work)
            except ValueError as exc:
                raise ToolError("bad_workdir", str(exc)) from None
        if mode == WORKSPACE and folders:
            raise ToolError(
                "invalid_arguments",
                "Workspace mode works only in the workspace folder. Copy what it needs there, "
                "or share folders in read-only mode.",
            )
        trusted_with_local_only = profile is not None and profile.local_only
        real_folders = check_folders(self.policy, list(folders), by_user=by_user or trusted_with_local_only)
        if profile is not None and profile.folders and mode == READ_ONLY:
            # The folders this brain always gets (its profile, written by the user). A local-only one
            # among them needs the profile's own local_only = true.
            for folder in check_folders(self.policy, list(profile.folders), by_user=trusted_with_local_only):
                if folder not in real_folders:
                    real_folders.append(folder)
        # A local-only folder is shared only when it (or a part of it) was named. One that merely sits
        # inside a shared parent folder stays shielded.
        shielded = tuple(
            dict.fromkeys(
                local
                for local in self.policy.local_only_paths
                if not any(f.is_relative_to(local) for f in real_folders)
                and any(local.is_relative_to(f) for f in real_folders)
            )
        )
        if model is None:
            # cloud.toml's default model is a Claude model name: it is not handed to another kind of agent.
            model = (profile.model if profile is not None else None) or (self.config.default_model if backend is self.backend else None)
        if model is not None and not _MODEL_RE.fullmatch(model):
            raise ToolError("invalid_arguments", "That is not a valid model name.")
        budget = budget_usd
        if budget is None and profile is not None and profile.budget_per_request is not None:
            budget = self.config.to_usd(profile.budget_per_request)  # profiles are written in the user's currency
        if budget is None:
            budget = self.config.budget_per_request_usd
        if isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget <= 0:
            raise ToolError("invalid_arguments", "The budget must be a positive amount.")
        spent, cap, money = self.spent_today(), self.config.budget_per_day_usd, self.config.money
        if getattr(backend, "priced", True) and spent + budget > cap:
            raise ToolError(
                "budget_exceeded",
                f"That would go over today's cloud budget: {money(spent)} of {money(cap)} is used, "
                f"and this request may use up to {money(budget)}.",
            )
        request = CloudRequest(
            task=text,
            mode=mode,
            folders=tuple(real_folders),
            model=model,
            budget_usd=float(budget),
            shielded=shielded,
            brain=profile.name if profile is not None else None,
            timeout_s=(profile.timeout_s if profile is not None else None) or (FULL_TIMEOUT_S if mode == FULL else None),
            workdir=work,
            local_only=profile is not None and profile.local_only,
            # Only the user's own requests can go unasked, and only as far as that brain's profile says.
            preapproved=by_user and profile is not None
            and (profile.ask == "never" or (profile.ask == "session" and profile.name in self._asked)),
            note=note,
        )  # fmt: skip
        if not new_session:
            request = dataclasses.replace(request, resume=self._sessions.get(self._session_key(request)))
        check = getattr(backend, "check", None)  # backend-specific checks, before the user is asked
        if check is not None:
            check(request)
        return request

    def describe(self, request: CloudRequest, reason: str | None = None) -> tuple[str, list[tuple[str, str]]]:
        folders = ", ".join(self._short(f) for f in request.folders) or "no folders (only the task text)"
        spent, cap, money = self.spent_today(), self.config.budget_per_day_usd, self.config.money
        backend = self._backend_of(request)
        codex = backend.name == "codex"
        details = [("Task", request.task)]
        if request.brain:
            details.append(("Brain", request.brain))
        if reason:
            details.append(("Why", reason))
        if request.mode == FULL:
            details += [
                ("Mode", "full (it works in your real folder; you approve every step that changes or runs something)"),
                ("Works in", f"{self._short(request.workdir)} (it can write only there)"),
                ("It can see", "your files, except the places under the privacy rules"
                               + ("" if request.local_only else " and your local-only folders")),
                ("Never", "root, system settings, forced pushes, writing outside that folder: refused without asking"),
                ("Not shown to you", "commands that only read (ls, cat, git status) run without a card"),
                ("Limits", f"{fullmode.MAX_APPROVALS} approvals and {(request.timeout_s or FULL_TIMEOUT_S) / 60:.0f} minutes for this run"),
                ("Network", "its commands can reach only: " + ", ".join(self.config.allowed_domains)),
            ]  # fmt: skip
        elif request.mode == WORKSPACE:
            workspace = self._short(self.config.workspace) if self.config.workspace else "the workspace folder"
            details += [
                ("Mode", "workspace (it can write files and run code, inside a sandbox)" if codex
                         else "workspace (it can write files, run code and use the web, inside a sandbox)"),
                ("Works in", f"{workspace} (the rest of your home folder is hidden from its commands)"),
                ("Network", "none: no web search, and its commands cannot reach the network" if codex
                            else "web search and fetch; its commands can reach only: " + ", ".join(self.config.allowed_domains)),
            ]  # fmt: skip
        else:
            details += [
                ("Mode", "read-only (it can read the folders below and change nothing; no network, no web)" if codex
                         else "read-only (it can read the folders below and change nothing)"),
                ("May read", folders),
            ]
            if request.shielded:
                kept = ", ".join(self._short(p) for p in request.shielded)
                details.append(("Not shared", f"{kept} (local-only, stays on this machine)"))
        details += [
            ("Model", request.model or ("Codex's own default" if codex else "the cloud agent's default")),
            ("Cost", "your ChatGPT plan's Codex allowance (it reports no price, so nothing is counted in the budget)")
            if not getattr(backend, "priced", True) else
            ("Budget", f"up to {money(request.budget_usd)} for this request "
                       f"(today: {money(spent)} of {money(cap)} used; estimates)"),
            ("Conversation", "continues the earlier cloud conversation" if request.resume else "new"),
            ("Note", "this leaves your machine and uses your cloud account"),
        ]
        return "Send this task to the cloud?", details

    def execute(self, request: CloudRequest, request_id: str | None = None, keep: bool = True) -> CloudResult:
        """``keep=False``: a run of its own, which the next request to that brain neither continues nor counts as asked for."""
        if request.mode == FULL:
            # Every step of the run goes through the user (``approver``) and into the audit log.
            def log(event: str, **fields: Any) -> None:
                self.audit.log(event, request_id=request_id, brain=request.brain, **fields)

            request = dataclasses.replace(request, ask=self.approver, log=log)
        backend = self._backend_of(request)
        result = backend.run(request)
        self.audit.log(
            "cloud_run",
            request_id=request_id,
            brain=request.brain,
            asked=not request.preapproved,
            backend=backend.name,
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
            tokens_in=result.tokens_in,
            tokens_out=result.tokens_out,
            answer_chars=len(result.text),
        )
        if keep and result.ok and result.session_id:
            self._sessions[self._session_key(request)] = result.session_id
        if keep and request.brain is not None:
            self._asked.add(request.brain)  # it ran: the user said yes, or the profile did
        return result

    def spent_today(self) -> float:
        """Estimated spend since local midnight, from the audit log: cloud runs (``cloud_run``) and the
        model calls of priced brains (``model_call`` events that carry a cost)."""
        today = datetime.now().astimezone().date()
        total = 0.0
        for event in self.audit.read():
            if event.get("event") not in ("cloud_run", "model_call"):
                continue
            try:
                when = datetime.fromisoformat(str(event.get("ts"))).astimezone().date()
                cost = float(event.get("cost_usd") or 0.0)
            except (TypeError, ValueError):
                continue
            if when == today:
                total += cost
        return total

    def _profile(self, name: str | None) -> Brain | None:
        """The cloud brain profile to use: the named one, else the default, else None (no profiles)."""
        if self.brains is None:
            if name is not None:
                raise ToolError("not_found", "There are no brain profiles (no brains.toml).")
            return None
        name = name if name is not None else self.brains.cloud
        if name is None:
            return None
        profile = self.brains.all.get(name)
        if profile is None:
            cloud = ", ".join(b.name for b in self.brains.all.values() if b.kind in AGENT_KINDS) or "none"
            raise ToolError("not_found", f"There is no brain called {name!r}. Cloud brains: {cloud}.")
        if profile.kind not in AGENT_KINDS:
            raise ToolError("not_a_cloud_brain", f"{name} is not a cloud agent: talk to it with /brain {name}.")
        return profile

    def modes_of(self, brain: str) -> tuple[str, ...]:
        """The modes this cloud brain can really be used in: what its profile allows and its program can do."""
        profile = self._profile(brain)
        backend = self._backend(profile)
        return tuple(m for m in MODES if m in backend.modes and (profile is None or m in profile.modes))

    def _backend(self, profile: Brain | None) -> CloudBackend:
        """The program behind this brain: its kind picks it. No profile: the default one."""
        if profile is None or profile.kind == "claude-code":
            return self.backend
        backend = self.backends.get(profile.kind)
        if backend is None:
            raise ToolError("unavailable", f"The brain {profile.name} is a {profile.kind} agent, and that is not set up here.")
        return backend

    def _backend_of(self, request: CloudRequest) -> CloudBackend:
        profile = self.brains.all.get(request.brain) if self.brains is not None and request.brain else None
        return self._backend(profile)

    @staticmethod
    def _session_key(request: CloudRequest) -> str:
        # One cloud conversation per brain and mode: sessions live per working folder, and two brains
        # should not share one conversation.
        return f"{request.brain or ''}:{request.mode}"

    def forget(self) -> None:
        """Start the next cloud request, in either mode, as a new conversation."""
        self._sessions.clear()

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
    return base / "abel" / "cloud.toml"


def _parse_config(data: dict, home: Path, path: Path) -> dict[str, Any]:
    def fail(why: str) -> CloudConfigError:
        return CloudConfigError(f"Invalid cloud config {path}: {why}")

    if set(data) - {"cloud"}:
        raise fail(f"unknown section(s) {sorted(set(data) - {'cloud'})}; only [cloud] is supported")
    cloud = data.get("cloud", {})
    if not isinstance(cloud, dict):
        raise fail("[cloud] must be a table")
    known = {"default_model", "budget_per_request", "budget_per_day", "timeout_s", "workspace",
             "currency", "usd_per_unit", "allowed_domains", "sandbox_allow_read"}  # fmt: skip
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

    def strings(key: str) -> list[str] | None:
        if key not in cloud:
            return None
        value = cloud[key]
        if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            raise fail(f"{key} must be a list of strings")
        return value

    domains = strings("allowed_domains")
    if domains is not None:
        if not all(_DOMAIN_RE.fullmatch(d) for d in domains):
            raise fail("allowed_domains entries must be plain domain names, e.g. 'pypi.org' or '*.rust-lang.org'")
        out["allowed_domains"] = tuple(domains)
    extra = strings("sandbox_allow_read")
    if extra is not None:
        if not all(e.startswith("~/") or os.path.isabs(e) for e in extra):
            raise fail("sandbox_allow_read entries must start with '/' or '~/'")
        out["sandbox_allow_read"] = tuple(home / e[2:] if e.startswith("~/") else Path(e) for e in extra)
    return out
