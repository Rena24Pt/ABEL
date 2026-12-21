"""Full mode: a trusted cloud agent works in one real folder, and every risky step is the user's call.

In read-only and workspace mode the cloud agent cannot touch the user's files. In full mode it
can: it runs outside any sandbox, in the folder the user chose, with their own rights. What keeps
that safe is that **nothing it wants to change or run happens unseen**: Claude Code hands every
permission prompt to ABEL (see ``approver.py``), and here each one is

1. **judged by fixed rules first** (``judge``). Some things are refused outright and the user is
   never even asked: becoming root, anything under the privacy rules, writing outside the working
   folder, force-pushing, wiping a disk, switching the machine off. A fixed list in code, not
   something the cloud agent or a setting can talk its way past;
2. **then shown to the user** as a card with the exact command or file, to be answered yes or no.
   No answer is a no. There is no "yes to everything".

A run is also bounded: a number of approvals and a time limit, besides the money budget.

What this does *not* promise: Claude Code runs read-only commands (``ls``, ``cat``, ``git status``)
and reads inside the working folder without a prompt, so those are not shown. And an approved
command runs as the user: the rules above are checks on what is asked for, not a sandbox.
"""

from __future__ import annotations

import os
import re
import secrets
import shlex
import socket
import stat
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path

from abel_core.permissions import PathDenied, Policy
from abel_core.tools.base import ConfirmRequest, PermissionLevel

MAX_APPROVALS = 30  # cards per run; after that every further step is refused
MAX_COMMAND_CHARS = 8000
PREVIEW_CHARS = 700
FULL_TOOLS = "Read,Grep,Glob,Write,Edit,Bash"
FULL_NOTE = (
    "You are working directly in the user's folder, not in a sandbox. Every command that is not read-only "
    "and every file you write is shown to the user, who allows or refuses it; a refusal is final, so do "
    "not retry the same thing in another form. You may only write inside the current folder. Never use "
    "sudo or touch system settings. Keep commands simple and one purpose each, so that the user can judge them."
)

# Words that make a command privileged or dangerous to the machine itself, wherever they stand in it.
_PRIVILEGE_RE = re.compile(r"(?:^|[\s;&|(){}`$'\"=])(?:sudo|doas|pkexec|su|run0|chroot)(?:\s|$)")
_MACHINE_RE = re.compile(
    r"(?:^|[\s;&|(){}`$'\"=/])(?:shutdown|reboot|poweroff|halt|mkfs(?:\.\w+)?|fdisk|parted|wipefs|sgdisk|cryptsetup"
    r"|insmod|rmmod|modprobe|iptables|nft|ufw|firewall-cmd|setenforce|visudo|passwd|usermod|useradd|chpasswd)(?:\s|$)"
)
_FORK_BOMB_RE = re.compile(r":\s*\(\s*\)\s*\{")
_NETWORK_RE = re.compile(r"(?:^|[\s;&|(){}`$'\"=/])(?:curl|wget|ssh|scp|sftp|rsync|nc|ncat|netcat|telnet|ftp|socat)(?:\s|$)")


class Verdict:
    """What the rules say about one step: refuse it (``reason``), or ask the user (``summary``, ``details``)."""

    def __init__(self, *, reason: str | None = None, summary: str = "", details: tuple[tuple[str, str], ...] = ()) -> None:
        self.reason, self.summary, self.details = reason, summary, details

    @property
    def refused(self) -> bool:
        return self.reason is not None


def _refuse(reason: str) -> Verdict:
    return Verdict(reason=reason)


def _preview(text: str) -> str:
    return text if len(text) <= PREVIEW_CHARS else f"{text[:PREVIEW_CHARS]}\n… ({len(text) - PREVIEW_CHARS} more characters)"


def _short(policy: Policy, path: Path) -> str:
    return f"~/{path.relative_to(policy.home)}" if path.is_relative_to(policy.home) and path != policy.home else str(path)


def _private_words(policy: Policy) -> list[str]:
    """How the private places can be written in a command: each denied folder as an absolute path,
    with ``~`` and with ``$HOME``, and each denied name."""
    words: list[str] = []
    home = str(policy.home)
    for path in policy.deny_paths:
        text = str(path)
        words.append(text)
        if text.startswith(home + "/"):
            rest = text[len(home) :]
            words += ["~" + rest, "$HOME" + rest, "${HOME}" + rest]
    return words + [name for name in policy.deny_names if len(name) >= 4]


def _judge_command(command: object, workdir: Path, policy: Policy) -> Verdict:
    if not isinstance(command, str) or not command.strip():
        return _refuse("That is not a command.")
    if len(command) > MAX_COMMAND_CHARS or "\x00" in command:
        return _refuse("That command is too long to be judged at a glance.")
    lowered = command.lower()
    if _PRIVILEGE_RE.search(command):
        return _refuse("It asks for root or another user's rights, which is never allowed.")
    if _MACHINE_RE.search(command) or _FORK_BOMB_RE.search(command):
        return _refuse("It touches the machine itself (disks, power, kernel, firewall, accounts), which is never allowed.")
    if re.search(r"(?:^|[\s;&|])dd\s[^;&|]*\bof=/dev/", command) or re.search(r">\s*/dev/(?:sd|nvme|vd|hd|mmcblk)", command):
        return _refuse("It writes to a disk device, which is never allowed.")
    if any(word.lower() in lowered for word in _private_words(policy)):
        return _refuse("It names a place that the privacy rules keep closed.")
    if re.search(r"\bgit\b[^;&|]*\bpush\b", command) and re.search(r"(?:\s--force(?:-with-lease)?\b|\s-[a-zA-Z]*f[a-zA-Z]*\b|\s\+\S)", command):
        return _refuse("A forced push rewrites history elsewhere, which is never allowed.")
    try:
        words = shlex.split(command, comments=False)
    except ValueError:
        words = command.split()
    if "rm" in words:
        flags = "".join(w.lstrip("-") for w in words if w.startswith("-") and not w.startswith("--"))
        recursive = "r" in flags.lower() or "--recursive" in words
        home = str(policy.home)
        broad = {"/", "/*", "~", "~/", "~/*", "$HOME", "$HOME/", "$HOME/*", "${HOME}", home, home + "/", home + "/*", ".", "./", "..", "../", "*"}
        if recursive and any(w in broad for w in words):
            return _refuse("It deletes a whole folder tree at once (the home folder, the root, or everything here).")
    details = [("Command", _preview(command)), ("In", _short(policy, workdir))]
    if _NETWORK_RE.search(command):
        details.append(("Note", "this command reaches the network"))
    return Verdict(summary="Let the cloud agent run this command?", details=tuple(details))


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or path.is_relative_to(folder)


def _real(path_text: object, workdir: Path, policy: Policy) -> Path | None:
    """The real path a tool names (relative to the working folder), if the privacy rules allow it at all."""
    if not isinstance(path_text, str) or not path_text or "\x00" in path_text or len(path_text) > 4096:
        return None
    path = Path(path_text)
    try:
        return policy.check_read(path if path.is_absolute() or path_text.startswith("~") else workdir / path)
    except PathDenied:
        return None


def judge(tool_name: object, tool_input: object, workdir: Path, policy: Policy, *, local_only: bool = False) -> Verdict:
    """What to do with one step the cloud agent wants to take. Never raises: what it cannot make
    sense of is refused."""
    if not isinstance(tool_name, str) or not isinstance(tool_input, dict):
        return _refuse("That is not a step I understand.")
    try:
        if tool_name == "Bash":
            return _judge_command(tool_input.get("command"), workdir, policy)
        if tool_name in ("Write", "Edit"):
            real = _real(tool_input.get("file_path"), workdir, policy)
            if real is None:
                return _refuse("That file is closed by the privacy rules, or is not a path.")
            if ".git" in real.parts:
                return _refuse("Git metadata is protected.")
            if not _inside(real, workdir):
                return _refuse("In full mode files are written only inside the folder you gave it.")
            if policy.is_local_only(real) and not local_only:
                return _refuse("That file is in a local-only folder, which this brain is not trusted with.")
            if tool_name == "Write":
                content = tool_input.get("content")
                if not isinstance(content, str):
                    return _refuse("That is not a file to write.")
                exists = real.exists()
                change = ("Replace the whole file with" if exists else "New file with") + f" {len(content)} characters:\n" + _preview(content)
                return Verdict(summary="Let the cloud agent write this file?", details=(("File", _short(policy, real)), ("Change", change)))
            old, new = tool_input.get("old_string"), tool_input.get("new_string")
            if not isinstance(old, str) or not isinstance(new, str):
                return _refuse("That is not an edit.")
            everywhere = " (every occurrence)" if tool_input.get("replace_all") is True else ""
            return Verdict(summary="Let the cloud agent change this file?",
                           details=(("File", _short(policy, real)), ("Replace" + everywhere, _preview(old)), ("With", _preview(new))))  # fmt: skip
        if tool_name in ("Read", "Grep", "Glob"):
            # Reading inside the working folder is not asked about by Claude Code; this is a read elsewhere.
            real = _real(tool_input.get("file_path") or tool_input.get("path"), workdir, policy)
            if real is None:
                return _refuse("That place is closed by the privacy rules, or is not a path.")
            if policy.is_local_only(real) and not local_only:
                return _refuse("That is in a local-only folder, which this brain is not trusted with.")
            return Verdict(summary="Let the cloud agent read outside the folder you gave it?",
                           details=(("Read", _short(policy, real)), ("With", tool_name)))  # fmt: skip
    except Exception:  # noqa: BLE001  (a rule that trips over odd input refuses; it never lets something through)
        return _refuse("That step could not be checked.")
    return _refuse(f"The tool {tool_name[:40]!r} is not part of full mode.")


def check_workdir(folder: Path | None, policy: Policy, *, local_only: bool = False) -> Path:
    """The folder a full-mode run works in, or ``ValueError`` with the reason it cannot be used."""
    if folder is None:
        raise ValueError("Full mode works in your current folder: set it first with /cd FOLDER.")
    try:
        real = policy.check_read(folder)
    except PathDenied:
        raise ValueError("That folder is closed by the privacy rules.") from None
    if not real.is_dir():
        raise ValueError("That folder does not exist any more.")
    if real == policy.home or policy.home.is_relative_to(real):
        raise ValueError("The whole home folder is too much for an agent that works in it. Choose a project's folder.")
    if not real.is_relative_to(policy.home):
        raise ValueError("An agent works only in a folder inside your home folder.")
    if policy.is_local_only(real) and not local_only:
        raise ValueError("That folder is local-only, and this brain is not trusted with local-only folders.")
    if any(deny.is_relative_to(real) for deny in policy.deny_paths):
        raise ValueError("That folder contains a place the privacy rules keep closed. Go into a more specific folder.")
    return real


class Gate:
    """Answers the permission helper during one full-mode run.

    It listens on a private socket (its own folder, mode 700; the socket mode 600) and accepts only
    requests that carry this run's token. Each is judged by the rules; what they do not refuse is
    put to the user through ``ask`` (one at a time). After ``MAX_APPROVALS`` questions every
    further step is refused. ``log(event_fields)`` records each step.
    """

    def __init__(self, workdir: Path, policy: Policy, ask: Callable[[ConfirmRequest], bool] | None,
                 log: Callable[..., None] | None = None, *, local_only: bool = False, max_approvals: int = MAX_APPROVALS) -> None:  # fmt: skip
        self.workdir, self.policy, self._ask, self._log = workdir, policy, ask, log
        self.local_only, self.max_approvals = local_only, max_approvals
        self.token = secrets.token_hex(24)
        self.asked = self.allowed = self.refused = 0
        self._folder = Path(tempfile.mkdtemp(prefix="abel-gate-", dir=_runtime_dir()))
        self.path = self._folder / "gate.sock"
        self._one_at_a_time = threading.Lock()
        self._closed = False
        self._listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)
        try:
            self._listener.bind(str(self.path))
        finally:
            os.umask(old_umask)
        self._listener.listen(8)
        threading.Thread(target=self._serve, daemon=True).start()

    def decide(self, tool_name: object, tool_input: object) -> dict:
        """The verdict for one step, as the helper returns it to Claude Code."""
        verdict = judge(tool_name, tool_input, self.workdir, self.policy, local_only=self.local_only)
        name = tool_name if isinstance(tool_name, str) else "?"
        with self._one_at_a_time:
            if verdict.refused:
                self.refused += 1
                self._record(name, tool_input, "refused_by_rule", verdict.reason)
                return {"behavior": "deny", "message": f"Refused by ABEL's rules: {verdict.reason}"}
            if self._ask is None:
                self.refused += 1
                self._record(name, tool_input, "nobody_to_ask", None)
                return {"behavior": "deny", "message": "Nobody is there to approve this."}
            if self.asked >= self.max_approvals:
                self.refused += 1
                self._record(name, tool_input, "limit", None)
                return {"behavior": "deny", "message": f"The limit of {self.max_approvals} approvals for one run is reached. Stop and report."}
            self.asked += 1
            request = ConfirmRequest(id=secrets.token_hex(6), action="cloud_step", level=PermissionLevel.CLOUD,
                                     summary=verdict.summary, details=verdict.details)  # fmt: skip
            try:
                approved = self._ask(request) is True  # a literal True, nothing "truthy"
            except Exception:  # noqa: BLE001
                approved = False
            if approved:
                self.allowed += 1
            else:
                self.refused += 1
            self._record(name, tool_input, "allowed" if approved else "declined", None)
            return {"behavior": "allow"} if approved else {"behavior": "deny", "message": "The user said no to this step."}

    def _record(self, tool_name: str, tool_input: object, outcome: str, reason: str | None) -> None:
        if self._log is None:
            return
        what = tool_input if isinstance(tool_input, dict) else {}
        shown = what.get("command") if tool_name == "Bash" else (what.get("file_path") or what.get("path"))
        try:
            self._log("cloud_step", tool=tool_name[:40], what=str(shown)[:2000] if shown is not None else None, outcome=outcome, reason=reason)
        except Exception:  # noqa: BLE001  (the verdict stands whether or not it could be written down)
            pass

    def _serve(self) -> None:
        import json
        import struct

        while not self._closed:
            try:
                conn, _ = self._listener.accept()
            except OSError:
                return

            def handle(conn: socket.socket = conn) -> None:
                with conn:
                    try:
                        _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")))
                        if uid != os.geteuid():
                            return
                        conn.settimeout(5)
                        data = b""
                        while b"\n" not in data and len(data) < 4 * 1024 * 1024:
                            chunk = conn.recv(65536)
                            if not chunk:
                                break
                            data += chunk
                        message = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
                        if not isinstance(message, dict) or not secrets.compare_digest(str(message.get("token", "")), self.token):
                            verdict = {"behavior": "deny", "message": "Not from this run."}
                        else:
                            conn.settimeout(None)
                            verdict = self.decide(message.get("tool_name"), message.get("input"))
                        conn.sendall(json.dumps(verdict).encode("utf-8") + b"\n")
                    except (OSError, ValueError):
                        return

            threading.Thread(target=handle, daemon=True).start()

    def close(self) -> None:
        self._closed = True
        try:
            self._listener.close()
        except OSError:
            pass
        for leftover in (self.path, self._folder / "mcp.json"):
            try:
                leftover.unlink()
            except OSError:
                pass
        try:
            self._folder.rmdir()
        except OSError:
            pass

    def mcp_config(self, python: str) -> Path:
        """The file that tells Claude Code how to start the helper for this run (private: it holds the token)."""
        import json

        from abel_core import approver

        config = {"mcpServers": {approver.SERVER: {
            "command": python, "args": ["-I", str(Path(approver.__file__).resolve())],
            "env": {"ABEL_APPROVE_SOCKET": str(self.path), "ABEL_APPROVE_TOKEN": self.token},
        }}}  # fmt: skip
        path = self._folder / "mcp.json"
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(config, out)
        return path


def _runtime_dir() -> str | None:
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    try:
        ok = os.path.isabs(runtime) and stat.S_ISDIR(os.stat(runtime).st_mode)
    except OSError:
        ok = False
    return runtime if ok else None


def wait_until(condition: Callable[[], bool], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()
