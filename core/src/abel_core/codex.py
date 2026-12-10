"""Codex as a second cloud agent: OpenAI's ``codex exec``, run unattended and shut in.

It fits behind the same ``CloudBackend`` interface as Claude Code (cloud.py), so the confirmation,
the outgoing check, the trust settings and the audit log are the same for both. What differs is how
the agent is shut in, and every flag below was checked against the real CLI (0.172; the probes are in
``docs/DECISIONS.md``):

- Codex's own "read-only" sandbox only stops writing: its commands can read the whole disk. So a run
  never uses it. It gets a **permission profile** instead, built for this one request: the whole
  file system is closed, then only what the user shared is opened (read-only mode), or the
  workspace folder (workspace mode).
- Private files *inside* a shared folder are closed one by one. Codex's name patterns are not
  enough for that (they are case-sensitive, stop at a depth, and a matched folder's contents stay
  readable), so the folders are walked here first, with the permission engine's own rules, and each
  private entry is denied by its exact path. The patterns are added as a second layer, for a file
  that appears after the walk.
- No network for its commands, no web search, and none of the user's own Codex setup: no config
  file, rules, project instructions (AGENTS.md), hooks, plugins, apps, skills or memories.
- It has no way to hand a permission prompt to another program in this mode, so there is no full
  mode for Codex: read-only and workspace only.

Codex reports tokens, not money (it runs on the user's ChatGPT plan), so its runs are not counted
against the money budget.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from abel_core.audit import default_audit_path
from abel_core.cloud import (
    READ_ONLY,
    WORKSPACE,
    CloudConfig,
    CloudRequest,
    CloudResult,
    _kill,
    _MODEL_RE,
    _SESSION_RE,
    sandbox_ready,
    workspace_folder,
)
from abel_core.permissions import Policy
from abel_core.tools import ToolError

PROFILE = "abel"
# Everything optional that a run could otherwise pick up from the user's Codex setup or reach out with.
SWITCHED_OFF = ("hooks", "apps", "plugins", "memories", "multi_agent", "image_generation",
                "browser_use", "computer_use", "goals", "tool_suggest")  # fmt: skip
GLOB_DEPTH = 32
MAX_SCAN_ENTRIES = 200_000  # a shared folder with more entries than this cannot be checked in time
MAX_SCAN_SECONDS = 5.0
MAX_PRIVATE = 600  # private entries inside what is shared; more than this: share something smaller
MAX_TABLE_BYTES = 100_000  # one command-line argument holds the whole table
MAX_OUTPUT_BYTES = 16 * 1024 * 1024  # the event stream carries every command's output
MAX_ERROR_CHARS = 300
_PATTERN_CHARS = set("*?[]{}")  # in a path these would be read as a pattern, not a name
_SAFE_PATTERN = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-*")


class CodexBackend:
    name = "codex"
    modes = (READ_ONLY, WORKSPACE)
    priced = False  # tokens are reported, money is not

    def __init__(self, policy: Policy, config: CloudConfig, *, binary: Path | str | None = None, state_dir: Path | None = None) -> None:
        self.policy = policy
        self.config = config
        self._binary = binary
        self._state_dir = Path(state_dir) if state_dir is not None else default_audit_path(policy.home).parent

    def check(self, request: CloudRequest) -> None:
        """Validate a request without starting or creating anything (raises ``ToolError``)."""
        self._arguments(request, self._working_folder(request, create=False), None)

    def run(self, request: CloudRequest) -> CloudResult:
        cwd = self._working_folder(request, create=False)
        self._arguments(request, cwd, None)  # validates the request: raises ToolError before anything starts
        binary = self._find_binary()
        if binary is None:
            return CloudResult("Codex is not installed (could not find 'codex').", False, "unavailable")
        cwd = self._working_folder(request, create=True)
        argv = self._arguments(request, cwd, self._program_folder(binary))
        prompt = f"{request.note}\n\n---\n\n{request.task}" if request.note else request.task
        env = {"HOME": str(self.policy.home), "PATH": f"{self.policy.home}/.local/bin:/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
        started = time.monotonic()
        try:
            proc = subprocess.Popen([binary, *argv], cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)  # fmt: skip
        except OSError:
            return CloudResult("Codex could not be started.", False, "unavailable")
        timeout = request.timeout_s or self.config.timeout_s
        try:
            stdout, _ = proc.communicate(input=prompt.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(proc)
            return CloudResult(f"The cloud agent did not finish within {timeout:.0f} s.", False, "timeout")
        return parse_events(stdout, request, int((time.monotonic() - started) * 1000))

    # --- building the call ---------------------------------------------------------

    def _arguments(self, request: CloudRequest, cwd: Path, program: Path | None) -> list[str]:
        if request.mode not in self.modes:
            raise ToolError("mode_unavailable", f"Codex cannot work in {request.mode} mode: read_only and workspace only.")
        if request.model is not None and not _MODEL_RE.fullmatch(request.model):
            raise ToolError("invalid_arguments", "That is not a valid model name.")
        if request.resume is not None and not _SESSION_RE.fullmatch(request.resume):
            raise ToolError("invalid_arguments", "That is not a valid session id.")
        if request.mode == WORKSPACE and request.folders:
            raise ToolError("invalid_arguments", "Workspace mode works only in the workspace folder. Copy what it needs there, or share folders in read-only mode.")
        if not sandbox_ready():
            raise ToolError("sandbox_unavailable", "Codex needs the sandbox tool (bubblewrap), and it is not installed.")
        argv = [
            "exec", "--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules", "--color", "never",
            "-c", "project_doc_max_bytes=0",  # no AGENTS.md from the folder or its parents
            "-c", 'web_search="disabled"',
            "-c", "skills.bundled.enabled=false",
            "-c", f'default_permissions="{PROFILE}"',
            "-c", f"permissions.{PROFILE}.filesystem={self._filesystem(request, cwd, program)}",
            "-c", f"permissions.{PROFILE}.network.enabled=false",
        ]  # fmt: skip
        for feature in SWITCHED_OFF:
            argv += ["--disable", feature]
        argv += ["-C", str(cwd)]
        if request.model is not None:
            argv += ["-m", request.model]
        if request.resume is not None:
            argv += ["resume", request.resume]
        return [*argv, "-"]  # the task comes on standard input, never as an argument

    def _filesystem(self, request: CloudRequest, cwd: Path, program: Path | None) -> str:
        """The profile's file rules as one TOML inline table: everything closed, then what is shared."""
        rules: dict[str, str] = {":root": "deny", ":minimal": "read", ":tmpdir": "deny", ":slash_tmp": "deny"}
        if program is not None:
            rules[str(program)] = "read"  # Codex starts itself again inside the sandbox
        opened = [cwd] if request.mode == WORKSPACE else [cwd, *request.folders]
        for folder in opened:
            _plain(folder)
            rules[str(folder)] = "write" if request.mode == WORKSPACE else "read"
        # Local-only folders the user did not share (the service worked that out), and in workspace
        # mode every local-only folder: nothing of those belongs in a sandbox it can write in.
        closed = [*request.shielded, *(self.policy.local_only_paths if request.mode == WORKSPACE else ())]
        private = self._private_inside(opened, closed)
        for path in private:
            _plain(path)
            rules[str(path)] = "deny"
        for folder in opened:  # second layer: a private name that appears after the walk
            for pattern in self.policy.deny_names:
                if set(pattern) <= _SAFE_PATTERN:
                    rules[f"{folder}/**/{pattern}"] = "deny"
        table = "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)}={json.dumps(v)}" for k, v in rules.items())
        table += f", glob_scan_max_depth={GLOB_DEPTH}}}"
        if len(table.encode("utf-8")) > MAX_TABLE_BYTES:
            raise _too_much()
        return table

    def _private_inside(self, opened: list[Path], closed: list[Path]) -> list[Path]:
        """Every private entry inside the opened folders, by exact path: what the denylist names, what
        its name patterns match (a matched folder is closed whole, so it is not walked), and the
        closed folders. Links are never followed; what they point at stays closed unless it is shared."""
        matcher = self.policy.private_matcher()
        found: dict[Path, None] = {}
        for path in (*self.policy.deny_paths, *closed):
            if any(path != folder and path.is_relative_to(folder) for folder in opened):
                found[path] = None
        seen, deadline = 0, time.monotonic() + MAX_SCAN_SECONDS
        for root in opened:
            stack = [str(root)]
            while stack:
                folder = stack.pop()
                try:
                    entries = list(os.scandir(folder))
                except OSError:
                    continue  # unreadable for us is unreadable for it: it runs as the same user
                for entry in entries:
                    seen += 1
                    if seen > MAX_SCAN_ENTRIES or time.monotonic() > deadline:
                        raise _too_much()
                    path = Path(entry.path)
                    if path in found:
                        continue
                    if matcher(folder, entry.name):
                        found[path] = None
                    elif entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
                if len(found) > MAX_PRIVATE:
                    raise _too_much()
        return list(found)

    def _working_folder(self, request: CloudRequest, create: bool) -> Path:
        """Read-only runs get a private empty folder; workspace runs happen in the workspace."""
        if request.mode == WORKSPACE:
            folder = workspace_folder(self.policy, self.config)
            if create and not folder.exists():
                folder.mkdir(mode=0o700, parents=True)
            return folder
        folder = self._state_dir / "codex-cwd"
        if create:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder.chmod(0o700)
        return folder

    def _program_folder(self, binary: str) -> Path | None:
        """Where Codex's own program lives, when that is inside the home folder (a per-user install):
        the sandbox must be able to read it, because everything else in the home folder is closed.
        Only a folder well below the home folder is opened, never a general one such as ~/.local."""
        real = Path(os.path.realpath(binary))
        root = real.parent.parent if real.parent.name == "bin" else real.parent
        if not root.is_relative_to(self.policy.home):
            return None  # a system install: covered by the minimal read set
        if len(root.relative_to(self.policy.home).parts) < 3 or _PATTERN_CHARS & set(str(root)):
            return None
        return root

    def _find_binary(self) -> str | None:
        if self._binary is not None:
            path = str(self._binary)
        else:
            path = shutil.which("codex", path=f"{self.policy.home}/.local/bin:/usr/local/bin:/usr/bin:/bin") or ""
        return path if path and os.path.isfile(path) and os.access(path, os.X_OK) else None


def _plain(path: Path) -> None:
    """Refuse a path that would not mean itself inside the rules (a pattern character, a control character)."""
    text = str(path)
    if _PATTERN_CHARS & set(text) or any(ord(c) < 32 or ord(c) == 127 for c in text):
        raise ToolError("cannot_protect", "One of those folders, or a private file inside one, has a name I cannot write "
                                          "into the cloud agent's rules safely. Share a more specific folder.")  # fmt: skip


def _too_much() -> ToolError:
    return ToolError("cannot_protect", "That is too much to check for private files before sharing it with Codex. Share a more specific folder.")


def parse_events(stdout: bytes, request: CloudRequest, duration_ms: int | None = None) -> CloudResult:
    """Read ``codex exec --json``: one event per line. The answer is the last agent message of a
    turn that completed; anything else is an error, never a guess."""
    bad = CloudResult("The cloud agent returned something I could not read.", False, "bad_output")
    if len(stdout) > MAX_OUTPUT_BYTES:
        return bad
    session = text = error = None
    turns = denials = tokens_in = tokens_out = 0
    events = 0
    for line in stdout.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            return bad
        if not isinstance(event, dict):
            return bad
        events += 1
        kind, item = event.get("type"), event.get("item")
        if kind == "thread.started" and isinstance(event.get("thread_id"), str) and _SESSION_RE.fullmatch(event["thread_id"]):
            session = event["thread_id"]
        elif kind == "item.completed" and isinstance(item, dict):
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                text = item["text"]
            elif item.get("status") == "declined":
                denials += 1
        elif kind == "turn.completed":
            turns += 1
            usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
            tokens_in += _count(usage.get("input_tokens"))
            tokens_out += _count(usage.get("output_tokens"))
        elif kind in ("turn.failed", "error"):
            detail: Any = event.get("error") if kind == "turn.failed" else event
            message = detail.get("message") if isinstance(detail, dict) else None
            error = message if isinstance(message, str) and message.strip() else "Codex reported an error."
    if events == 0:
        return bad
    common = {"session_id": session, "cost_usd": 0.0, "turns": turns or None, "duration_ms": duration_ms, "denials": denials,
              "model": request.model, "tokens_in": tokens_in or None, "tokens_out": tokens_out or None}  # fmt: skip
    if error is not None:
        return CloudResult(" ".join(error.split())[:MAX_ERROR_CHARS], False, "cloud_error", **common)
    if turns == 0 or not text:
        return CloudResult("Codex stopped without an answer.", False, "cloud_error", **common)
    return CloudResult(text, True, None, **common)


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0
