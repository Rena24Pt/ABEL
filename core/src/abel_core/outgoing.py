"""Outgoing check: what may leave this machine in a cloud request.

Runs before the user is asked to confirm, so a request that must not be sent is refused
outright instead of relying on the user to spot the problem in a confirmation box.

Two checks:

- **The task text** must not look like it contains a secret. The local model writes the
  task, and it may have copied text from a file it read (prompt injection can ask for
  exactly that), so high-confidence secret shapes are blocked: private key blocks, cloud
  and API tokens, JWTs, WireGuard keys, and ``password = <value>`` style assignments.
  The error names the *kind* of secret, never the text that matched.
- **The folders** the cloud agent may read must each pass the permission engine, exist,
  and not be so broad that approving them means approving everything (the home folder).

This is a safety net, not a guarantee: a secret in an unusual format gets through, which
is why the confirmation still shows the exact text that will be sent.
"""

from __future__ import annotations

import re
from pathlib import Path

from abel_core.permissions import PathDenied, Policy
from abel_core.tools.base import ToolError

MAX_TASK_CHARS = 4000
MAX_FOLDERS = 5

# The key-header patterns are assembled from pieces so that this file does not itself contain
# a key header: secret scanners (including this repo's commit hook) would flag it.
_KEY_BEGIN = "-----" + "BEGIN "
_KEY_WORDS = "PRIVATE" + " KEY"

# (rule name, what to call it in a message, pattern)
_SECRET_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("private_key", "a private key", re.compile(_KEY_BEGIN + r"[A-Z0-9 ]*" + _KEY_WORDS + "-----")),
    ("pgp_private_key", "a PGP private key", re.compile(_KEY_BEGIN + "PGP " + _KEY_WORDS + " BLOCK-----")),
    ("aws_access_key", "an AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", "a GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}")),
    ("github_pat", "a GitHub token", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{22,}")),
    ("anthropic_key", "an Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("openai_key", "an API key", re.compile(r"\bsk-(?!ant-)[A-Za-z0-9_-]{20,}")),
    ("slack_token", "a Slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}")),
    ("google_api_key", "a Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}")),
    ("jwt", "a login token (JWT)", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")),
    ("wireguard_key", "a WireGuard private key", re.compile(r"\bPrivateKey\s*=\s*[A-Za-z0-9+/]{43}=")),
    (
        "password_assignment",
        "a password or token value",
        # name = value, where the value is 8+ characters with both letters and digits
        # ("password: required" and "token = true" are not secrets).
        re.compile(
            r"(?i)\b(?:password|passwd|pwd|secret|token|api[_-]?key)\b\s*[:=]\s*[\"']?"
            r"(?=[^\s\"']*[0-9])(?=[^\s\"']*[A-Za-z])[^\s\"']{8,}"
        ),
    ),
)


_KEY_BLOCK = re.compile(_KEY_BEGIN + r"[A-Z0-9 ]*" + _KEY_WORDS + r"(?: BLOCK)?-----.*?(?:-----END [A-Z0-9 ]*-----|\Z)", re.DOTALL)


def find_secrets(text: str) -> list[str]:
    """Names of the secret rules that match ``text`` (never the matched text)."""
    return [name for name, _, pattern in _SECRET_RULES if pattern.search(text)]


BLANK = "[removed: looked like a secret]"


def blank_secrets(text: str) -> str:
    """``text`` with everything a secret rule matches replaced by ``BLANK``: for text that is kept
    (a saved chat) rather than sent, where refusing the whole of it would lose the rest."""
    # A private key first, and whole: the rules above know a key by its first line, which is enough to
    # refuse a text but would leave the key's body standing here. From that line to the END line, or
    # to the end of the text when the last line is missing.
    text = _KEY_BLOCK.sub(BLANK, text)
    for _, _, pattern in _SECRET_RULES:
        text = pattern.sub(BLANK, text)
    return text


def check_task(text: str) -> str:
    """Return the trimmed task text if it may be sent, else raise ``ToolError``."""
    if not isinstance(text, str) or "\x00" in text:
        raise ToolError("invalid_arguments", "The task is not valid text.")
    text = text.strip()
    if not text:
        raise ToolError("invalid_arguments", "The task is empty.")
    if len(text) > MAX_TASK_CHARS:
        raise ToolError("invalid_arguments", f"The task is too long (max {MAX_TASK_CHARS} characters).")
    found = find_secrets(text)
    if found:
        kinds = sorted({label for name, label, _ in _SECRET_RULES if name in found})
        raise ToolError(
            "outgoing_blocked",
            f"That task looks like it contains {', '.join(kinds)}, so it will not be sent. "
            "Remove the secret and try again.",
        )
    return text


def check_folders(policy: Policy, folders: list[str], *, by_user: bool = False) -> list[Path]:
    """Return the real paths of the folders the cloud agent may read, or raise ``ToolError``.

    A local-only folder (the user's notes vault, for example) is refused unless the user is the one
    sharing it (``by_user``): the local model may read such folders but never propose them.
    """
    if len(folders) > MAX_FOLDERS:
        raise ToolError("invalid_arguments", f"At most {MAX_FOLDERS} folders can be shared in one request.")
    checked: list[Path] = []
    for folder in folders:
        try:
            real = policy.check_read(folder)
        except PathDenied as exc:
            raise ToolError(exc.code, str(exc)) from None
        if not by_user and policy.is_local_only(real):
            raise ToolError(
                "local_only",
                "That folder is local-only, so I can't propose sending it to the cloud. "
                "You can share it yourself with /cloud --folder.",
            )
        if real == policy.home or policy.home.is_relative_to(real):
            raise ToolError("folder_too_broad", "The whole home folder is too much to share. Pick a sub-folder.")
        if not real.exists():
            raise ToolError("not_found", "That folder does not exist.")
        if not real.is_dir():
            raise ToolError("not_a_folder", "That is a file, not a folder.")
        if real not in checked:
            checked.append(real)
    return checked
