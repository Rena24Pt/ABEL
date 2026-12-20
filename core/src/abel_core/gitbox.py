"""Git's execution boundary. No repository discovery by host Git, including during preflight.

The only Git commands outside bubblewrap are version and config parsers, run from /.
Mount a new config from a small vocabulary of data. Even a concurrent rename of
the original cannot add instructions to that mount. No fallback to ordinary Git.
"""
from __future__ import annotations

import contextlib
import functools
import os
import re
import selectors
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

GIT = "/usr/bin/git"
ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1",
       "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"}
OID = re.compile(r"[0-9a-f]{40}")
NAME = r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,199}"


class Unsafe(ValueError):
    pass


@functools.cache
def check_version():
    version = subprocess.check_output([GIT, "--version"], env=ENV, cwd="/", timeout=5)
    match = re.match(rb"git version (\d+)\.(\d+)", version)
    if not match or tuple(map(int, match.groups())) < (2, 45):
        raise Unsafe("Protected Git needs Git 2.45 or later.")


def regular(file: Path, limit=1_048_576) -> bytes:
    fd = os.open(file, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Unsafe("Expected a regular Git file.")
        data = stream.read(limit + 1)
        if len(data) > limit or b"\0" in data:
            raise Unsafe("Invalid or oversized Git metadata.")
        return data


@dataclass(frozen=True)
class Layout:
    top: Path
    common: Path
    own: Path


def layout(folder: Path) -> Layout | None:
    folder = folder.resolve(strict=True)
    for top in (folder, *folder.parents):
        mark = top / ".git"
        if mark.is_symlink():
            raise Unsafe("A linked .git path cannot be protected.")
        if mark.is_dir():
            if not (mark / "HEAD").exists():
                return None
            own = common = mark
        elif mark.exists():
            line = regular(mark, 4096).decode().rstrip("\n")
            if not line.startswith("gitdir: ") or "\n" in line:
                raise Unsafe("Invalid worktree link.")
            own = (top / line[8:]).resolve(strict=True)
            common = own.parent.parent
            if (own.parent.name != "worktrees" or common.name != ".git"
                    or regular(own / "commondir", 4096).strip() != b"../.."
                    or (own / regular(own / "gitdir", 4096).decode().rstrip("\n")).resolve() != mark):
                raise Unsafe("This worktree was moved or has unsupported Git links.")
        else:
            continue
        if (os.path.lexists(common / "commondir") or os.path.lexists(common / "objects/info/alternates")
                or os.path.lexists(common / "config.worktree") or os.path.lexists(own / "config.worktree")
                or any(p.is_symlink() for p in (common / "objects", common / "refs", own / "HEAD"))):
            raise Unsafe("Git alternates, redirected metadata and per-worktree config are unsupported.")
        return Layout(top, common, own)
    return None


def fields(data: bytes):
    check_version()
    done = subprocess.run([GIT, "config", "--no-includes", "--file", "-", "-z", "--list"],
                          input=data, capture_output=True, timeout=5, cwd="/", env=ENV)
    if done.returncode:
        raise Unsafe("Git could not read the configuration.")
    for item in done.stdout.decode().split("\0"):
        if item:
            key, sep, value = item.partition("\n")
            yield key, value if sep else "true"


def setting(key, value):
    section, *sub, name = key.split(".")
    group = ' "' + ".".join(sub) + '"' if sub else ""
    if not value.isprintable():
        raise Unsafe("Unsupported control character in Git configuration.")
    value = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'[{section}{group}]\n{name} = "{value}"\n'


def config(data, *, writing=False, bare=False):
    lines = []
    remotes = set()
    for key, value in fields(data):
        if key.startswith("extensions.") and key != "extensions.relativeworktrees":
            raise Unsafe("Unsupported Git extension. Use a standard SHA-1 repository with file refs.")
        if writing and (key.startswith(("filter.", "include.", "includeif.", "gpg.", "credential.", "hook."))
                        or key in {"core.worktree", "core.fsmonitor", "core.hookspath", "core.sshcommand",
                                   "core.alternaterefscommand", "core.editor", "core.pager", "gc.recentobjectshook",
                                   "diff.external", "log.showsignature", "commit.gpgsign"}
                        or key.endswith((".command", ".driver", ".textconv", ".receivepack", ".uploadpack", ".vcs"))):
            raise Unsafe(f"Git refused a repository setting ({key[:80]!r}). Inspect .git/config.")
        if key in {"core.repositoryformatversion", "core.filemode", "core.autocrlf", "core.eol", "core.ignorecase",
                   "core.symlinks", "user.name", "user.email", "extensions.relativeworktrees"} or re.fullmatch(
                rf"branch\.{NAME}\.(remote|merge)|remote\.{NAME}\.(url|fetch)", key):
            if key.startswith("remote.") and key.endswith(".fetch"):
                remote = key[7:-6]
                if value != f"+refs/heads/*:refs/remotes/{remote}/*":
                    raise Unsafe("Unsupported remote tracking refspec.")
            if key.startswith("remote.") and key.endswith(".url"):
                if key in remotes:
                    raise Unsafe("More than one URL for a remote.")
                remotes.add(key)
            lines.append(setting(key, value))
        elif writing and key.endswith(".pushurl"):
            raise Unsafe("Separate push URLs are unsupported.")
    if bare:
        lines.append("[core]\nbare = true\nhooksPath = /dev/null\n")
    return "".join(lines).encode()


def global_value(home, key):
    env = {"HOME": str(home), "PATH": ENV["PATH"], "GIT_CONFIG_NOSYSTEM": "1"}
    done = subprocess.run([GIT, "config", "--global", "--no-includes", "--type=path", "--get", key],
                          env=env, cwd="/", capture_output=True, timeout=5)
    if done.returncode not in (0, 1):
        raise Unsafe("Cannot read the global Git configuration.")
    return done.stdout.decode().removesuffix("\n")


def hooks(home, repo):
    value = global_value(home, "core.hooksPath")
    if not value or value == "/dev/null":
        return Path("/dev/null")
    path = Path(value)
    if not path.is_absolute() or path.resolve() != path or not path.is_dir() or path.is_relative_to(repo):
        raise Unsafe("Global hooks need an absolute directory outside the project.")
    return path


def offline():
    """Classic BPF for seccomp on Arch x86-64. Reject compat/x32 ABIs, socket,
    socketpair and io_uring_setup. No inherited sockets. Works inside a namespace
    where creating another loopback interface is forbidden."""
    if os.uname().machine != "x86_64":
        raise Unsafe("The Git sandbox needs x86-64.")
    rules = [(0x20, 0, 0, 4), (0x15, 1, 0, 0xC000003E), (6, 0, 0, 0),
             (0x20, 0, 0, 0), (0x35, 0, 1, 0x40000000), (6, 0, 0, 0)]
    for number in (41, 53, 425):
        rules += [(0x15, 0, 1, number), (6, 0, 0, 0x50001)]
    return b"".join(struct.pack("HBBI", *rule) for rule in [*rules, (6, 0, 0, 0x7fff0000)])


def base():
    return ["/usr/bin/bwrap", "--unshare-all", "--share-net", "--die-with-parent", "--cap-drop", "ALL",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib", "/lib64", "--dev", "/dev", "--tmpfs", "/tmp"]


def execute(options, command, *, env=None, data=b"", files=(), network=False, timeout=10,
            errors=False, limit=16 << 20, truncate=False):
    with contextlib.ExitStack() as stack:
        fds = []
        def feed(content):
            fd = os.memfd_create("git-input")
            stack.callback(os.close, fd)
            fds.append(fd)
            os.write(fd, content)
            os.lseek(fd, 0, 0)
            return str(fd)

        argv = base() + list(map(str, options))
        if not network:
            argv += ["--seccomp", feed(offline())]
        for target, content in files:
            argv += ["--ro-bind-data", feed(content), str(target)]
        source = stack.enter_context(tempfile.TemporaryFile())
        source.write(data)
        source.seek(0)
        proc = subprocess.Popen([*argv, "--", *command], stdin=source, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT if errors else subprocess.PIPE, cwd="/",
                                env=ENV | (env or {}), pass_fds=fds, start_new_session=True)
        end = time.monotonic() + timeout
        output, error = bytearray(), bytearray()
        try:
            with selectors.DefaultSelector() as streams:
                streams.register(proc.stdout, selectors.EVENT_READ, output)
                if proc.stderr:
                    streams.register(proc.stderr, selectors.EVENT_READ, error)
                while streams.get_map():
                    ready = streams.select(max(0, end - time.monotonic()))
                    if not ready or time.monotonic() >= end:
                        raise subprocess.TimeoutExpired(GIT, timeout)
                    for key, _ in ready:
                        chunk = os.read(key.fd, 65536)
                        if not chunk:
                            streams.unregister(key.fd)
                            continue
                        key.data.extend(chunk)
                        if len(error) > 1 << 20 or len(output) > limit:
                            if truncate and len(output) > limit:
                                return 0, bytes(output[:limit])
                            raise Unsafe("Git output exceeded the safety limit.")
            proc.wait(timeout=max(0, end - time.monotonic()))
        except subprocess.TimeoutExpired:
            raise Unsafe("Protected Git took too long and was stopped.") from None
        finally:
            if proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
        if proc.returncode < 0 or (proc.returncode and (error or output).startswith(b"bwrap:")):
            raise Unsafe("Git isolation failed. Check bubblewrap and user namespaces.")
        return proc.returncode, bytes(output)


def metadata(common, writing):
    """Build the common directory in memory. A file mount on real config alone
    would leave a race with someone atomically replacing it in the parent."""
    args = ["--tmpfs", common]
    for name in ("HEAD", "packed-refs", "objects", "refs", "logs", "worktrees", "info", "index", "shallow"):
        path = common / name
        if path.is_symlink():
            raise Unsafe("Symlinks in Git metadata are unsupported.")
        if path.exists():
            writable = writing and name in ("objects", "refs", "logs", "worktrees")
            args += ["--bind" if writable else "--ro-bind", path, path]
    return args


def run(folder, args, *, writing=False, home=None, snapshot=None, local=None, network=False, index=None, **kwargs):
    folder = Path(folder)
    at = layout(folder)
    if not at:
        return 128, b""
    if at.top == Path("/") or not str(at.top).isprintable():
        raise Unsafe("Cannot isolate this project path.")
    from abel_core import git_upgrade
    git_upgrade.check(at)
    raw = regular(at.common / "config")
    if snapshot is not None and snapshot != raw:
        raise Unsafe("Git configuration changed. Look again.")
    files = [(at.common / "config", config(raw, writing=writing))]
    options = []
    env = {"GIT_DIR": str(at.own), "GIT_WORK_TREE": str(at.top)}
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    hook = Path("/dev/null")
    if home:
        if writing and (at.own != at.common or any(os.path.lexists(at.common / name) for name in
                ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge", "sequencer"))):
            raise Unsafe("Finish the current Git operation in the main checkout first.")
        if writing:
            hook = hooks(home, at.top)
            if hook != Path("/dev/null"):
                options += ["--ro-bind", hook.parent, hook.parent]
        identity = ""
        for key in ("name", "email"):
            if value := global_value(home, "user." + key):
                identity += setting("user." + key, value)
        files[0] = (files[0][0], identity.encode() + files[0][1])
        env["HOME"] = str(home)
        if network:
            options += ["--ro-bind", "/etc", "/etc"]
            if (home / ".ssh").is_dir():
                options += ["--ro-bind", home / ".ssh", home / ".ssh"]
            if sock := os.environ.get("SSH_AUTH_SOCK"):
                options += ["--ro-bind", sock, sock]
                env["SSH_AUTH_SOCK"] = sock
            env["GIT_SSH_COMMAND"] = "/usr/bin/ssh -o BatchMode=yes"
    options += ["--ro-bind", at.top, at.top]
    if writing and args[0] == "worktree" and args[1] == "add":
        (at.common / "worktrees").mkdir(exist_ok=True)
    options += metadata(at.common, writing)
    if writing and home and args[0] == "--literal-pathspecs":
        options += ["--bind", at.own, "/index"]
        env["GIT_INDEX_FILE"] = "/index/index"
    if args[0] == "worktree":
        parent = Path(args[-2] if args[1] == "add" else args[-1]).parent
        if at.top.is_relative_to(parent) or parent.resolve() != parent:
            raise Unsafe("Choose a separate worktree directory.")
        options += ["--bind", parent, parent]
    if local:
        if local.is_relative_to(at.top) or at.top.is_relative_to(local) or os.path.lexists(local / "objects/info/alternates"):
            raise Unsafe("Choose an independent bare remote.")
        options += metadata(local, True)
        files.append((local / "config", config(regular(local / "config"), writing=True, bare=True)))
    command = [GIT, "--no-pager", "-c", f"core.hooksPath={hook}", "-c", "core.fsmonitor=false",
               "-c", "color.ui=false", "-c", "core.quotepath=false", "-c", "gc.auto=0",
               "-c", "protocol.allow=never", "-c", "protocol.file.allow=always",
               "-c", "protocol.https.allow=always", "-c", "protocol.ssh.allow=always", *args]
    return execute([*options, "--chdir", folder], command, files=files, env=env, network=network, **kwargs)


if __name__ == "__main__":
    # tmux cannot pass a seccomp descriptor. Open it in the shell's supervisor.
    fd = os.memfd_create("git-shell", flags=0)
    os.write(fd, offline())
    os.lseek(fd, 0, 0)
    argv = [*base(), "--seccomp", str(fd), *sys.argv[1:]]
    os.execv(argv[0], argv)
