"""Git tools. Reading (status, diff, log) runs without asking; changing (commit, push) asks first.

All operations use gitbox. Only trusted global hooks run on owner changes.
A confirmation binds the checkout, config snapshot and HEAD to this request.
Commit messages, file names and diffs are data from the repository: like every tool result
they go back to the model marked as untrusted.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from abel_core import gitbox, git_trust
from abel_core.context import Context
from abel_core.outgoing import blank_secrets
from abel_core.permissions import MAX_PATH_CHARS, PathDenied, Policy
from abel_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult

_BRANCH_RE = re.compile(r"^## (?P<branch>.+?)(?:\.\.\.(?P<upstream>\S+))?(?: \[(?P<track>[^\]]+)\])?$")
_REPO_HELP = "Folder of the repository, e.g. '~/Projects/demo'. Leave empty for the current folder."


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

    def run(self, repo, args, *, read_only=True, stdin=None, max_bytes=None, timeout_s=None,
            snapshot=None, local=None, network=False, ssh=False):
        if self._binary and str(self._binary) != gitbox.GIT:
            raise ToolError("tool_unavailable", "Protected Git requires the system Git.")
        if args[0] in ("status", "diff"):
            args = [args[0], "--ignore-submodules=dirty", *args[1:]]
        if args[0] == "log":
            args = ["log", "--no-show-signature", *args[1:]]
        try:
            code, out = gitbox.run(repo, args, writing=not read_only, home=self.policy.home,
                                   snapshot=snapshot, local=local, network=network, ssh=ssh, data=(stdin or "").encode(),
                                   limit=max_bytes or 1024 * 1024, truncate=args[0] == "diff",
                                   timeout=timeout_s or self.policy.subprocess_timeout_s, errors=not read_only)
            return code, out.decode("utf-8", "replace")
        except gitbox.Unsafe as exc:
            raise ToolError("git_failed", str(exc)) from None
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ToolError("git_failed", "Cannot establish Git isolation. Check the repository and bubblewrap.") from None

    def snapshot(self, repo):
        try:
            at = gitbox.layout(repo)
            if not at or at.own != at.common:
                raise gitbox.Unsafe("Commit and push from the main checkout only.")
            raw = gitbox.regular(at.common / "config")
            gitbox.config(raw, writing=True)
            head = self.run(repo, ["rev-parse", "--verify", "HEAD"])[1].strip()
            branch = self.branch(repo)
            if not branch:
                raise gitbox.Unsafe("Switch to a branch in the main checkout first.")
            return repo, raw, head, branch, git_trust.read(self.policy.home, repo)
        except gitbox.Unsafe as exc:
            raise ToolError("git_failed", str(exc)) from None
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ToolError("git_failed", "Cannot check this Git configuration.") from None

    def checked(self, params, plan):
        current = self.snapshot(plan["repo"])
        if params._shown != (plan, current) or current[3] != plan["branch"]:
            raise ToolError("git_failed", "The repository changed after confirmation. Look again.")
        if "remote" in plan:
            urls = [value for key, value in gitbox.fields(current[1]) if key == f"remote.{plan['remote']}.url"]
            if urls != [plan["destination"]]:
                raise ToolError("git_failed", "The remote changed. Look again.")
        return current[1], current[4]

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
        if not parts or "\x00" in path or path.startswith(("-", ":")) or os.path.isabs(path) or ".." in parts or parts[0] == ".git":
            raise ToolError("invalid_arguments", "The path must be an ordinary path inside the repository.")
        self._allowed(repo / path)
        return path

    def branch(self, repo: Path) -> str | None:
        """The current branch, or None on a detached HEAD."""
        code, out = self.run(repo, ["symbolic-ref", "--short", "-q", "HEAD"])
        return out.strip() if code == 0 and out.strip() else None

    def hooks(self, folder: Path, names: tuple[str, ...]) -> str:
        """Which of these hooks will run, for the confirmation: hooks stay on, so the user should see them."""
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


# --- read tools ----------------------------------------------------------------------


class RepoParams(BaseModel):
    _shown: tuple | None = PrivateAttr(None)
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
_COMMIT_HOOKS = ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "post-index-change", "reference-transaction")
_PUSH_HOOKS = ("pre-push", "reference-transaction")
_CHANGE_TIMEOUT_S = 120.0  # hooks and the network take longer than a status


def _tail(output: str, limit: int = 1500) -> str:
    output = blank_secrets(re.sub(r"(?<=://)[^/@\s]+@", "***@", output.strip()))
    output = "".join(c for c in output if c.isprintable() or c == "\n")
    return output if len(output) <= limit else "[…] " + output[-limit:]


class GitCommitParams(BaseModel):
    _shown: tuple | None = PrivateAttr(None)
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
        params._shown = (plan, self.git.snapshot(plan["repo"]))
        if params._shown[1][4].signing:
            raise ToolError("git_failed", "Global commit.gpgSign requires signing. Commit in a trusted signing environment.")
        files = "\n".join(f"{word}: {path}" for word, path in plan["changes"])
        return "Commit these files?", [
            ("Repository", self.git.short(plan["repo"])),
            ("Branch", plan["branch"] or "detached HEAD"),
            ("Files", files),
            ("Message", plan["message"]),
            ("Author", f"{plan['author']} (the identity git has for this repository)"),
            ("Hooks", self.git.hooks(params._shown[1][4].hooks, _COMMIT_HOOKS)),
        ]

    def run(self, params: GitCommitParams) -> ToolResult:
        plan = self._plan(params)
        snapshot = self.git.checked(params, plan)
        repo, files = plan["repo"], plan["files"]
        code, out = self.git.run(repo, ["--literal-pathspecs", "add", "--", *files], snapshot=snapshot, read_only=False, timeout_s=_CHANGE_TIMEOUT_S)
        if code != 0:
            raise ToolError("git_failed", f"git could not stage those files:\n{_tail(out)}")
        staged_output = out
        code, out = self.git.run(repo, ["--literal-pathspecs", "commit", "--quiet", "--only", "-F", "-", "--", *files], snapshot=snapshot, read_only=False,
                                 stdin=plan["message"], timeout_s=_CHANGE_TIMEOUT_S)  # fmt: skip
        if code != 0:
            raise ToolError("git_failed", f"The commit did not go through (the files are still staged). git said:\n{_tail(out)}")
        _, commit = self.git.run(repo, ["rev-parse", "--short", "HEAD"])
        subject = plan["message"].splitlines()[0]
        return ToolResult(
            data={"repo": str(repo), "commit": commit.strip(), "branch": plan["branch"], "files": files, "subject": subject,
                  "git_output": _tail(staged_output + out)},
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
        params._shown = (plan, self.git.snapshot(plan["repo"]))
        target = f"{plan['branch']} → {plan['remote']}/{plan['target'].removeprefix('refs/heads/')}"
        commits = plan["commits"][:20] + (["… and more"] if len(plan["commits"]) > 20 else [])
        return "Push these commits?", [
            ("Repository", self.git.short(plan["repo"])),
            ("Remote", f"{plan['remote']} ({plan['url']})"),
            ("Branch", target + (" (new branch on the remote)" if plan["new_branch"] else "")),
            ("Commits", "\n".join(commits) or "none that the remote lacks"),
            ("Hooks", self.git.hooks(params._shown[1][4].hooks, _PUSH_HOOKS)),
            ("Note", "never a force-push: if the remote has commits you lack, this fails"),
        ]

    def run(self, params: RepoParams) -> ToolResult:
        plan = self._plan(params)
        repo, remote, branch = plan["repo"], plan["remote"], plan["branch"]
        snapshot = self.git.checked(params, plan)
        oid = params._shown[1][2]
        if not gitbox.OID.fullmatch(oid):
            raise ToolError("git_failed", "Cannot verify the commit to push.")
        args = ["push", "--receive-pack=git-receive-pack", "--", remote, f"{oid}:{plan['target']}"]
        code, out = self.git.run(repo, args, read_only=False, timeout_s=_CHANGE_TIMEOUT_S,
                                 snapshot=snapshot, local=plan["local"], network=not plan["local"],
                                 ssh=not plan["local"] and not plan["destination"].startswith("https://"))
        if code != 0:
            raise ToolError("git_failed", f"The push did not go through. git said:\n{_tail(out)}")
        if plan["new_branch"]:
            # The sandbox sees only an immutable config. Set tracking separately under Git's lock.
            config = repo / ".git/config"
            lock = config.with_name("config.lock")
            try:
                with lock.open("xb") as file:
                    # Keep the inode open through cleanup so its number cannot be reused.
                    created = os.fstat(file.fileno())
                    installed = False
                    try:
                        os.fchmod(file.fileno(), 0o600)
                        if gitbox.regular(config) != snapshot[0]:
                            raise gitbox.Unsafe("Config changed.")
                        extra = gitbox.setting(f"branch.{branch}.remote", remote) + gitbox.setting(f"branch.{branch}.merge", plan["target"])
                        file.write(snapshot[0] + b"\n" + extra.encode())
                        file.flush()
                        if not gitbox.owns(lock, created):
                            raise gitbox.Unsafe("Config lock changed.")
                        lock.replace(config)
                        installed = True
                    finally:
                        if not installed and gitbox.owns(lock, created):
                            lock.unlink(missing_ok=True)
            except (OSError, ValueError):
                raise ToolError("git_failed", "Pushed, but could not set tracking. Check Git configuration.") from None
        return ToolResult(
            data={"repo": str(repo), "remote": remote, "branch": branch, "commits": len(plan["commits"]),
                  "new_branch": plan["new_branch"], "git_output": _tail(out)},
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
        if not all(re.fullmatch(gitbox.NAME, name) for name in (remote, branch, target)) or not target.startswith("refs/heads/"):
            raise ToolError("git_failed", "Unsupported Git branch or remote.")
        url = git.run(repo, ["remote", "get-url", "--push", remote])[1].strip()
        local = None
        if url.startswith("/"):
            local = Path(url)
            if local.resolve() != local or not (local / "HEAD").is_file() or not (local / "objects").is_dir():
                raise ToolError("git_failed", "A local push needs an absolute path to a bare repository.")
        elif not re.fullmatch(r"(?:https://|ssh://|[\w.-]+@[\w.-]+:)[^\s]+", url):
            raise ToolError("git_failed", "Unsupported Git transport.")
        code, log = git.run(repo, ["log", "-n21", "--no-color", "--pretty=format:%h %s", *log_range])
        if code:
            raise ToolError("git_failed", "Git could not list the commits to push.")
        commits = [line for line in log.splitlines() if line.strip()]
        if has_upstream and not commits:
            raise ToolError("nothing_to_push", "Everything on this branch is already on the remote.")
        return {"repo": repo, "branch": branch, "remote": remote, "target": target, "new_branch": not has_upstream,
                "local": local, "destination": url, "url": re.sub(r"(?<=://)[^/@\s]+@", "***@", url), "commits": commits}  # fmt: skip
