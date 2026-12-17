"""Git tools. Reading (status, diff, log) runs without asking; changing (commit, push) asks first.

How git is run:

- argument lists only, an absolute binary path, ``git -C <repo>`` with a path the permission
  engine checked, ``--`` before anything that came from the model;
- a small environment (HOME for the user's identity, hooks and SSH; no credentials prompt);
- **no programs from the repository's own config during reads.** A repository can name
  programs for git to run (``core.fsmonitor`` on every status, external diff drivers, textconv,
  ``filter.*`` on each changed file), so those are switched off, and submodules, which have a
  config of their own, are not looked into: looking at a repository must not execute it;
- **denied files stay out.** A tracked ``.env`` would otherwise reach the model through a diff:
  denied names and folders are excluded from diffs and hidden from status lists;
- output is capped and every call has a timeout.

Changing tools:

- ``git_commit`` commits only the files that were named (never "everything"), with the message
  on stdin and the identity git already has. No ``--no-verify``, ``--amend`` or ``--author``.
- ``git_push`` pushes only the current branch, to its upstream or to the repository's existing
  remote, with an explicit refspec and no ``+``: it can never force. Credentials in the remote
  URL are masked in the confirmation. The program that receives the push and the ssh command
  are pinned, because a repository's config could otherwise point them at any program.
- Hooks stay on for both (they are the user's own checks), and the confirmation lists which
  ones will run. Running a repository's hooks is running its code: commit and push only in
  repositories you trust, which is what the confirmation is for.
- Everything that can be refused is refused in ``describe``, before the user is asked.

Commit messages, file names and diffs are data from the repository: like every tool result
they go back to the model marked as untrusted.
"""

from __future__ import annotations

import os
import re
import selectors
import shutil
import signal
import subprocess
import time
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from abel_core.context import Context
from abel_core.permissions import MAX_PATH_CHARS, PathDenied, Policy
from abel_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult

SAFE_PATH = "/usr/bin:/bin"
_PASS_THROUGH = ("SSH_AUTH_SOCK", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "DISPLAY")  # ssh agent, signing prompts
_HARDENING = [
    "--no-pager",
    "-c", "core.fsmonitor=false",  # a repo config could name a program to run on every status
    "-c", "core.pager=cat",
    "-c", "protocol.ext.allow=never",  # ext:: remotes run arbitrary commands
    "-c", "color.ui=false",
    "-c", "core.quotepath=false",
]  # fmt: skip
_BRANCH_RE = re.compile(r"^## (?P<branch>.+?)(?:\.\.\.(?P<upstream>\S+))?(?: \[(?P<track>[^\]]+)\])?$")
_REPO_HELP = "Folder of the repository, e.g. '~/Projects/demo'. Leave empty for the current folder."


LIST_FILTERS = ("config", "--show-scope", "--name-only", "-z", "--get-regexp", r"^filter\.")


def filters_off(listed: str) -> dict[str, str]:
    """What ``LIST_FILTERS`` printed, as an environment in which those programs do not run. Only the repository's
    own: the ones in the user's global config are theirs."""
    told = listed.split("\0")
    names = [name for scope, name in zip(told[::2], told[1::2]) if scope not in ("global", "system")]
    off = {"GIT_CONFIG_COUNT": str(len(names))}  # not with -c: a name may hold a "="
    for n, name in enumerate(names):
        off |= {f"GIT_CONFIG_KEY_{n}": name, f"GIT_CONFIG_VALUE_{n}": "false" if name.endswith(".required") else ""}
    return off


class GitRunner:
    """Finds the repository a request is about and runs git in it."""

    def __init__(self, policy: Policy, context: Context, binary: Path | str | None = None) -> None:
        self.policy = policy
        self.context = context
        self._binary = binary

    def repo(self, folder: str) -> Path:
        """The top folder of the repository ``folder`` (or the current folder) is in."""
        target: str | Path = folder.strip()
        if not target:
            if self.context.cwd is None:
                raise ToolError("no_folder", "I don't know which repository you mean. Name the folder, or set one with /cd.")
            target = self.context.cwd
        real = self._allowed(target)
        if not real.exists():
            raise ToolError("not_found", "That folder does not exist.")
        if not real.is_dir():
            raise ToolError("not_a_folder", "That is a file, not a folder.")
        code, out = self.run(real, ["rev-parse", "--show-toplevel"])
        if code != 0 or not out.strip():
            raise ToolError("not_a_repo", "That folder is not inside a git repository.")
        return self._allowed(out.strip())

    def run(
        self,
        repo: Path,
        args: list[str],
        *,
        read_only: bool = True,
        stdin: str | None = None,
        max_bytes: int | None = None,
        timeout_s: float | None = None,
        env_extra: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        """Run ``git <args>`` in ``repo``. Returns (exit code, output); stderr is included for changes."""
        binary = str(self._binary) if self._binary else shutil.which("git", path=SAFE_PATH)
        if not binary:
            raise ToolError("tool_unavailable", "git is not installed.")
        env = {"HOME": str(self.policy.home), "PATH": SAFE_PATH, "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0"}
        env.update({k: os.environ[k] for k in _PASS_THROUGH if k in os.environ})
        if read_only:
            env["GIT_OPTIONAL_LOCKS"] = "0"  # do not even refresh the index
            if args[0] in ("status", "diff"):  # these read the files themselves
                env.update(filters_off(self.run(repo, list(LIST_FILTERS))[1]))
                args = [args[0], "--ignore-submodules=dirty", *args[1:]]
        env.update(env_extra or {})
        limit = max_bytes if max_bytes is not None else 1024 * 1024
        try:
            proc = subprocess.Popen(
                [binary, "-C", str(repo), *_HARDENING, *args],
                env=env,
                stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL if read_only else subprocess.STDOUT,
                start_new_session=True,
                close_fds=True,
            )
        except OSError:
            raise ToolError("tool_unavailable", "git could not be started.") from None
        if stdin is not None:
            try:
                proc.stdin.write(stdin.encode("utf-8"))
                proc.stdin.close()
            except BrokenPipeError:
                pass
        deadline = time.monotonic() + (timeout_s or self.policy.subprocess_timeout_s)
        chunks: list[bytes] = []
        total = 0
        fd = proc.stdout.fileno()
        with selectors.DefaultSelector() as sel:
            sel.register(fd, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not sel.select(remaining):
                    _kill(proc)
                    raise ToolError("timeout", "git took too long and was stopped.")
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > limit:  # enough: stop git instead of reading a huge diff into memory
                    _kill(proc)
                    return 0, b"".join(chunks)[:limit].decode("utf-8", errors="replace")
        try:
            code = proc.wait(timeout=max(0.1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            _kill(proc)
            raise ToolError("timeout", "git took too long and was stopped.") from None
        finally:
            proc.stdout.close()
        return code, b"".join(chunks).decode("utf-8", errors="replace")

    def shields(self, repo: Path) -> list[str]:
        """Pathspecs that keep denied names and folders out of a diff."""
        specs: list[str] = []
        for name in self.policy.deny_names:
            specs += [f":(exclude,glob,icase)**/{name}", f":(exclude,glob,icase)**/{name}/**"]
        for denied in self.policy.deny_paths:
            if denied != repo and denied.is_relative_to(repo):
                specs.append(f":(exclude,literal){denied.relative_to(repo).as_posix()}")
        return list(dict.fromkeys(specs))

    def inside(self, repo: Path, path: str) -> str:
        """Validate a path the model gave, relative to the repository, and return it."""
        parts = Path(path).parts
        if not path or "\x00" in path or path.startswith("-") or os.path.isabs(path) or ".." in parts or parts[0] == ".git":
            raise ToolError("invalid_arguments", "The path must be an ordinary path inside the repository.")
        self._allowed(repo / path)
        return path

    def branch(self, repo: Path) -> str | None:
        """The current branch, or None on a detached HEAD."""
        code, out = self.run(repo, ["symbolic-ref", "--short", "-q", "HEAD"])
        return out.strip() if code == 0 and out.strip() else None

    def hooks(self, repo: Path, names: tuple[str, ...]) -> str:
        """Which of these hooks will run, for the confirmation: hooks stay on, so the user should see them."""
        code, out = self.run(repo, ["rev-parse", "--git-path", "hooks"])
        folder = (repo / out.strip()) if code == 0 and out.strip() else repo / ".git/hooks"
        found = [n for n in names if (folder / n).is_file() and os.access(folder / n, os.X_OK)]
        return f"{', '.join(found)} (in {self.short(folder)})" if found else "none"

    def short(self, path: Path) -> str:
        home = self.policy.home
        return f"~/{path.relative_to(home)}" if path.is_relative_to(home) and path != home else str(path)

    def _allowed(self, path: str | Path) -> Path:
        try:
            return self.policy.check_read(path)
        except PathDenied as exc:
            raise ToolError(exc.code, str(exc)) from None


def _kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait()
    if proc.stdout:
        proc.stdout.close()


# --- read tools ----------------------------------------------------------------------


class RepoParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repo: str = Field(default="", max_length=MAX_PATH_CHARS, description=_REPO_HELP)


class GitStatus(Tool):
    """Show the state of a git repository: branch, how far it is ahead of or behind its remote, and
    which files are staged, changed or new. Use it before talking about what would be committed
    or pushed. Private files are not listed.
    """

    name = "git_status"
    level = PermissionLevel.READ
    Params = RepoParams

    def __init__(self, git: GitRunner) -> None:
        self.git = git

    def run(self, params: RepoParams) -> ToolResult:
        repo = self.git.repo(params.repo)
        code, out = self.git.run(repo, ["status", "--porcelain=v1", "-z", "--branch", "--untracked-files=normal"])
        if code != 0:
            raise ToolError("git_failed", "git could not read the status of that repository.")
        return ToolResult(data=(data := _parse_status(self.git.policy, repo, out)), audit={
            "repo": str(repo), "branch": data["branch"], "changed": len(data["staged"]) + len(data["unstaged"]),
            "untracked": len(data["untracked"]), "hidden": data["hidden"],
        })  # fmt: skip


def _parse_status(policy: Policy, repo: Path, out: str) -> dict:
    fields = out.split("\0")
    data: dict = {"repo": str(repo), "branch": None, "upstream": None, "ahead": 0, "behind": 0,
                  "staged": [], "unstaged": [], "untracked": [], "hidden": 0, "truncated": False}  # fmt: skip
    i = 0
    while i < len(fields):
        entry = fields[i]
        i += 1
        if entry.startswith("## "):
            match = _BRANCH_RE.match(entry)
            if match:
                branch = match["branch"].removeprefix("No commits yet on ")
                data["branch"] = None if branch.startswith("HEAD (no branch)") else branch
                data["upstream"] = match["upstream"]
                for part in (match["track"] or "").split(", "):
                    for word in ("ahead", "behind"):
                        if part.startswith(word + " "):
                            data[word] = int(part.split()[1])
            continue
        if len(entry) < 4:
            continue
        x, y, path = entry[0], entry[1], entry[3:]
        if x in "RC" or y in "RC":
            i += 1  # a rename or copy has a second field: the old name
        if not policy.is_readable(repo / path):
            data["hidden"] += 1
            continue
        if x == "?" and y == "?":
            data["untracked"].append(path)
            continue
        if x not in " ?!":
            data["staged"].append(path)
        if y not in " ?!":
            data["unstaged"].append(path)
    for key in ("staged", "unstaged", "untracked"):
        if len(data[key]) > policy.max_results:
            data[key], data["truncated"] = data[key][: policy.max_results], True
    data["clean"] = not (data["staged"] or data["unstaged"] or data["untracked"] or data["hidden"])
    return data


class GitDiffParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repo: str = Field(default="", max_length=MAX_PATH_CHARS, description=_REPO_HELP)
    staged: bool = Field(default=False, description="true: what is staged for the next commit. false: changes not staged yet.")
    path: str = Field(default="", max_length=MAX_PATH_CHARS, description="Only this file or folder, relative to the repository. Empty: everything.")


class GitDiff(Tool):
    """Show what changed in a git repository's files: a summary and the changed lines. Long diffs
    are cut off and marked "truncated". Private files are left out.
    """

    name = "git_diff"
    level = PermissionLevel.READ
    Params = GitDiffParams

    def __init__(self, git: GitRunner) -> None:
        self.git = git

    def run(self, params: GitDiffParams) -> ToolResult:
        repo = self.git.repo(params.repo)
        target = self.git.inside(repo, params.path) if params.path else "."
        limit = self.git.policy.max_read_bytes
        args = ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--stat", "--patch"]
        if params.staged:
            args.append("--cached")
        code, out = self.git.run(repo, [*args, "--", target, *self.git.shields(repo)], max_bytes=limit + 1)
        if code != 0:
            raise ToolError("git_failed", "git could not produce that diff.")
        truncated = len(out.encode("utf-8")) > limit
        if truncated:
            out = out.encode("utf-8")[:limit].decode("utf-8", errors="ignore")
        return ToolResult(
            data={"repo": str(repo), "staged": params.staged, "diff": out, "truncated": truncated},
            audit={"repo": str(repo), "staged": params.staged, "bytes": len(out.encode("utf-8")), "truncated": truncated},
        )


class GitLogParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repo: str = Field(default="", max_length=MAX_PATH_CHARS, description=_REPO_HELP)
    count: int = Field(default=10, ge=1, le=30, description="How many of the latest commits to show.")


class GitLog(Tool):
    """List the latest commits of a git repository: short hash, author, date and subject, newest first."""

    name = "git_log"
    level = PermissionLevel.READ
    Params = GitLogParams

    def __init__(self, git: GitRunner) -> None:
        self.git = git

    def run(self, params: GitLogParams) -> ToolResult:
        repo = self.git.repo(params.repo)
        code, out = self.git.run(
            repo, ["log", f"-n{params.count}", "--no-color", "--date=short", "--pretty=format:%h%x1f%an%x1f%ad%x1f%s%x1e"]
        )
        commits = []
        for record in out.split("\x1e") if code == 0 else []:
            parts = record.strip("\n").split("\x1f")
            if len(parts) == 4:
                commits.append(dict(zip(("hash", "author", "date", "subject"), parts, strict=True)))
        return ToolResult(data={"repo": str(repo), "commits": commits}, audit={"repo": str(repo), "commits": len(commits)})


# --- changing tools: commit and push ask first ----------------------------------------

_STATE_WORDS = {"?": "new", "A": "new", "M": "modified", "D": "deleted", "R": "renamed", "T": "type changed"}
_COMMIT_HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit")
_PUSH_HOOKS = ("pre-push",)
_CHANGE_TIMEOUT_S = 120.0  # hooks and the network take longer than a status


def _tail(output: str, limit: int = 1500) -> str:
    output = output.strip()
    return output if len(output) <= limit else "[…] " + output[-limit:]


class GitCommitParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repo: str = Field(default="", max_length=MAX_PATH_CHARS, description=_REPO_HELP)
    message: str = Field(min_length=1, max_length=2000, description="The commit message: a short summary line, optionally a blank line and more detail.")
    files: list[str] = Field(
        min_length=1, max_length=50,
        description="The files to commit, relative to the repository, e.g. ['src/app.py']. Only files the user means: never a folder.",
    )  # fmt: skip


class GitCommit(Tool):
    """Commit the named files in a git repository. The user is shown the files and the message and
    asked for a yes first, so call this straight away when asked to commit.

    Use git_status first to see what changed. Commit only the files the user means, with a message
    that says what changed. Private files cannot be committed.
    """

    name = "git_commit"
    level = PermissionLevel.CHANGE
    Params = GitCommitParams

    def __init__(self, git: GitRunner) -> None:
        self.git = git

    def describe(self, params: GitCommitParams) -> tuple[str, list[tuple[str, str]]]:
        plan = self._plan(params)
        files = "\n".join(f"{word}: {path}" for word, path in plan["changes"])
        return "Commit these files?", [
            ("Repository", self.git.short(plan["repo"])),
            ("Branch", plan["branch"] or "detached HEAD"),
            ("Files", files),
            ("Message", plan["message"]),
            ("Author", f"{plan['author']} (the identity git has for this repository)"),
            ("Hooks", self.git.hooks(plan["repo"], _COMMIT_HOOKS)),
        ]

    def run(self, params: GitCommitParams) -> ToolResult:
        plan = self._plan(params)
        repo, files = plan["repo"], plan["files"]
        code, out = self.git.run(repo, ["add", "--", *files], read_only=False, timeout_s=_CHANGE_TIMEOUT_S)
        if code != 0:
            raise ToolError("git_failed", f"git could not stage those files:\n{_tail(out)}")
        code, out = self.git.run(repo, ["commit", "--only", "-F", "-", "--", *files], read_only=False,
                                 stdin=plan["message"], timeout_s=_CHANGE_TIMEOUT_S)  # fmt: skip
        if code != 0:
            raise ToolError("git_failed", f"The commit did not go through (the files are still staged). git said:\n{_tail(out)}")
        _, commit = self.git.run(repo, ["rev-parse", "--short", "HEAD"])
        subject = plan["message"].splitlines()[0]
        return ToolResult(
            data={"repo": str(repo), "commit": commit.strip(), "branch": plan["branch"], "files": files, "subject": subject},
            audit={"repo": str(repo), "commit": commit.strip(), "branch": plan["branch"], "files": len(files)},
        )

    def _plan(self, params: GitCommitParams) -> dict:
        git = self.git
        repo = git.repo(params.repo)
        message = params.message.strip()
        if not message or "\x00" in message:
            raise ToolError("invalid_arguments", "The commit message is empty.")
        files = list(dict.fromkeys(git.inside(repo, f) for f in params.files))
        if any((repo / f).is_dir() for f in files):
            raise ToolError("invalid_arguments", "Name the files to commit, not a folder.")
        identity = [git.run(repo, ["config", key])[1].strip() for key in ("user.name", "user.email")]
        if not all(identity):
            raise ToolError("git_identity", "Git does not know who you are here: user.name and user.email are not set.")
        code, out = git.run(repo, ["status", "--porcelain=v1", "-z", "--untracked-files=all", "--", *files])
        if code != 0:
            raise ToolError("git_failed", "git could not check those files.")
        changes: list[tuple[str, str]] = []
        fields, i = out.split("\0"), 0
        while i < len(fields):
            entry = fields[i]
            i += 1
            if len(entry) < 4:
                continue
            if entry[0] in "RC" or entry[1] in "RC":
                i += 1
            mark = entry[0] if entry[0] not in " " else entry[1]
            changes.append((_STATE_WORDS.get(mark, mark), entry[3:]))
        if not changes:
            missing = [f for f in files if not (repo / f).exists()]
            if missing:
                raise ToolError("not_found", f"{missing[0]} does not exist in that repository.")
            raise ToolError("nothing_to_commit", "None of those files has changes to commit.")
        return {"repo": repo, "files": files, "message": message, "branch": git.branch(repo),
                "author": identity[0], "changes": changes}  # fmt: skip


class GitPush(Tool):
    """Push the current branch of a git repository to its remote. The user is shown the remote, the
    branch and the commits and asked for a yes first, so call this straight away when asked to push.

    It never force-pushes: if the remote has commits the local branch lacks, the push fails and you
    should say so.
    """

    name = "git_push"
    level = PermissionLevel.CHANGE
    Params = RepoParams

    def __init__(self, git: GitRunner) -> None:
        self.git = git

    def describe(self, params: RepoParams) -> tuple[str, list[tuple[str, str]]]:
        plan = self._plan(params)
        target = f"{plan['branch']} → {plan['remote']}/{plan['target'].removeprefix('refs/heads/')}"
        commits = plan["commits"][:20] + (["… and more"] if len(plan["commits"]) > 20 else [])
        return "Push these commits?", [
            ("Repository", self.git.short(plan["repo"])),
            ("Remote", f"{plan['remote']} ({plan['url']})"),
            ("Branch", target + (" (new branch on the remote)" if plan["new_branch"] else "")),
            ("Commits", "\n".join(commits) or "none that the remote lacks"),
            ("Hooks", self.git.hooks(plan["repo"], _PUSH_HOOKS)),
            ("Note", "never a force-push: if the remote has commits you lack, this fails"),
        ]

    def run(self, params: RepoParams) -> ToolResult:
        plan = self._plan(params)
        repo, remote, branch = plan["repo"], plan["remote"], plan["branch"]
        args = [
            # A repository's config could point these at any program: pin them. For the receiving
            # program only the --receive-pack option works: git keeps the first configured value of
            # remote.<name>.receivepack, and the repository's config is read before "-c" (tested).
            "-c", "core.sshCommand=ssh -o BatchMode=yes",
            "push",
            "--receive-pack=git-receive-pack",
            *(["--set-upstream"] if plan["new_branch"] else []),
            remote,
            f"refs/heads/{branch}:{plan['target']}",  # explicit, and no leading "+": never a force-push
        ]  # fmt: skip
        code, out = self.git.run(repo, args, read_only=False, timeout_s=_CHANGE_TIMEOUT_S,
                                 env_extra={"GIT_SSH_COMMAND": "ssh -o BatchMode=yes"})  # fmt: skip
        if code != 0:
            raise ToolError("git_failed", f"The push did not go through. git said:\n{_tail(out)}")
        return ToolResult(
            data={"repo": str(repo), "remote": remote, "branch": branch, "commits": len(plan["commits"]),
                  "new_branch": plan["new_branch"]},
            audit={"repo": str(repo), "remote": remote, "branch": branch, "commits": len(plan["commits"])},
        )  # fmt: skip

    def _plan(self, params: RepoParams) -> dict:
        git = self.git
        repo = git.repo(params.repo)
        branch = git.branch(repo)
        if branch is None:
            raise ToolError("detached_head", "That repository is not on a branch (detached HEAD), so there is nothing to push.")
        has_upstream = git.run(repo, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"])[0] == 0
        if has_upstream:
            remote = git.run(repo, ["config", f"branch.{branch}.remote"])[1].strip()
            target = git.run(repo, ["config", f"branch.{branch}.merge"])[1].strip()
            log_range = ["@{u}..HEAD"]
        else:
            remotes = git.run(repo, ["remote"])[1].split()
            remote = "origin" if "origin" in remotes else (remotes[0] if len(remotes) == 1 else "")
            target = f"refs/heads/{branch}"
            log_range = ["HEAD", "--not", f"--remotes={remote}"]
        if not remote or remote == "." or not target:
            raise ToolError("no_remote", "That repository has no remote to push to.")
        url = git.run(repo, ["remote", "get-url", "--push", remote])[1].strip()
        _, log = git.run(repo, ["log", "-n21", "--no-color", "--pretty=format:%h %s", *log_range])
        commits = [line for line in log.splitlines() if line.strip()]
        if has_upstream and not commits:
            raise ToolError("nothing_to_push", "Everything on this branch is already on the remote.")
        return {"repo": repo, "branch": branch, "remote": remote, "target": target, "new_branch": not has_upstream,
                "url": re.sub(r"(?<=://)[^/@\s]+@", "***@", url), "commits": commits}  # fmt: skip
