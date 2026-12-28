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


class Moved(Unsafe):
    pass


@functools.cache
def check_version():
    version = subprocess.check_output([GIT, "--version"], env=ENV, cwd="/", timeout=5)
    match = re.match(rb"git version (\d+)\.(\d+)", version)
    if not match or tuple(map(int, match.groups())) < (2, 45):
        raise Unsafe("Protected Git needs Git 2.45 or later.")


def owns(path, identity):
    try:
        return os.path.samestat(path.lstat(), identity)
    except FileNotFoundError:
        return False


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
            try:
                own = (top / line[8:]).resolve(strict=True)
            except (OSError, RuntimeError) as exc:
                raise Moved("This worktree was moved or its Git link cannot be resolved.") from exc
            common = own.parent.parent
            if (own.parent.name != "worktrees" or common.name != ".git"
                    or regular(own / "commondir", 4096).strip() != b"../.."
                    or (own / regular(own / "gitdir", 4096).decode().rstrip("\n")).resolve() != mark):
                raise Moved("This worktree was moved or has unsupported Git links.")
        else:
            continue
        if (os.path.lexists(common / "commondir") or os.path.lexists(common / "objects/info/alternates")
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
        if key == "extensions.worktreeconfig":
            if writing:
                raise Unsafe("Sparse or per-worktree Git configurations support inspection only. Use a full checkout for agents.")
            continue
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
                narrow = re.fullmatch(rf"\+?refs/heads/({NAME}):refs/remotes/{re.escape(remote)}/\1", value)
                if value != f"+refs/heads/*:refs/remotes/{remote}/*" and not narrow:
                    if writing:
                        raise Unsafe("Unsupported remote tracking refspec. Use a standard branch mapping.")
                    continue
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
        for target, content, *mode in files:
            if isinstance(content, dict):
                # Replace a whole include directory, including its membership.
                # Never bind over a host symlink or leave a writable overlay.
                argv += ["--tmpfs", str(target)]
                for name, body in content.items():
                    if Path(name).name != name or name in ("", ".", ".."):
                        raise Unsafe("Invalid sandbox file name.")
                    argv += ["--ro-bind-data", feed(body), str(target / name)]
                argv += ["--remount-ro", str(target)]
                continue
            if mode:
                argv += ["--perms", format(mode[0], "o")]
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


def require_full(at):
    if os.path.lexists(at.common / "shallow"):
        raise Unsafe("Shallow clones support inspection only for agent work. Use a full clone for private branches.")
    if any(os.path.lexists(path / "config.worktree") for path in (at.common, at.own)):
        raise Unsafe("Sparse or per-worktree settings require a full checkout for private branches.")
    config(regular(at.common / "config"), writing=True)


def run(folder, args, *, writing=False, home=None, snapshot=None, local=None, network=False, ssh=False, index=None, **kwargs):
    try:
        folder = Path(folder).resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise Unsafe("Cannot resolve the Git working folder. Check the path and its symbolic links.") from exc
    at = layout(folder)
    if not at:
        return 128, b""
    if at.top == Path("/") or not str(at.top).isprintable():
        raise Unsafe("Cannot isolate this project path.")
    from abel_core import git_upgrade, git_runtime
    git_upgrade.check(at)
    raw = regular(at.common / "config")
    if snapshot is not None and snapshot[0] != raw:
        raise Unsafe("Git configuration changed. Look again.")
    safe = config(raw, writing=writing)
    extra = at.own / "config.worktree"
    if os.path.lexists(extra):
        if writing:
            raise Unsafe("Per-worktree settings support inspection only. Use a full checkout for changes.")
        for key, value in fields(regular(extra)):
            if key not in {"core.sparsecheckout", "core.sparsecheckoutcone", "index.sparse"}:
                raise Unsafe("Only sparse checkout settings are supported in config.worktree.")
            safe += setting(key, value).encode()
    files = [(at.common / "config", safe)]
    options = []
    env = {"GIT_DIR": str(at.own), "GIT_WORK_TREE": str(at.top)}
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    hook = Path("/dev/null")
    owner_index = False
    if home and writing:
        match list(args):
            case ["--literal-pathspecs", "add" | "commit", *_] if not network and not local:
                owner_index = True
            case ["push", "--receive-pack=git-receive-pack", "--", _, _] if bool(network) != bool(local):
                pass
            case _:
                raise Unsafe("Unsupported owner Git operation.")
    with_identity = home and (writing or args[0] == "config")
    # check-ignore -q is only used to decide whether to copy instructions.
    # A guest does not receive private global ignore patterns.
    use_ignore = (args[0] in ("status", "ls-files") or tuple(args[:2]) == ("worktree", "remove")
                  or args[0] == "check-ignore" and "-q" not in args)
    if with_identity or use_ignore:
        from abel_core import git_trust
        settings = git_trust.read(home or Path.home(), at.top, ignores_only=not with_identity)
        if settings.ignores:
            files.append(("/opt/abel/excludes", settings.ignores))
            files[0] = (files[0][0], files[0][1] + b"[core]\nexcludesFile=/opt/abel/excludes\n")
    if with_identity:
        if snapshot is not None and snapshot[1] != settings:
            raise Unsafe("Global Git settings or hooks changed. Review the action again.")
        if writing and (at.own != at.common or any(os.path.lexists(at.common / name) for name in
                ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-apply", "rebase-merge", "sequencer"))):
            raise Unsafe("Finish the current Git operation in the main checkout first.")
        if writing:
            if settings.signing and owner_index:
                raise Unsafe("Global commit.gpgSign requires a trusted signing environment.")
            hook = git_runtime.hooks(settings, home, options, files)
            if settings.hooks != Path("/dev/null") or network:
                files.append(("/etc/passwd", git_runtime.account(home)))
        files[0] = (files[0][0], settings.identity.encode() + files[0][1])
        env["HOME"] = str(home)
        if network:
            git_runtime.network(home, ssh, options, files, env)
    options += ["--ro-bind", at.top, at.top]
    if tuple(args) == ("worktree", "list", "--porcelain", "-z"):
        if writing:
            raise Unsafe("Worktree discovery is read-only.")
    elif args[0] == "worktree":
        if not writing:
            raise Unsafe("Unexpected worktree operation.")
        match list(args):
            case ["worktree", "add", "-q", "-b", branch, destination, tip] if OID.fullmatch(tip) and re.fullmatch(r"abel[/-]" + NAME, branch):
                require_full(at)
                (at.common / "worktrees").mkdir(exist_ok=True)
            case ["worktree", "remove", destination]:
                target = layout(Path(destination))
                if not target or target.common != at.common or target.own == target.common or str(target.top) != destination:
                    raise Unsafe("Cannot verify the worktree selected for removal.")
            case _:
                raise Unsafe("Unsupported protected worktree operation.")
        parent = Path(destination).parent
        if at.top.is_relative_to(parent) or parent.resolve() != parent or parent.is_relative_to(at.common):
            raise Unsafe("Choose a separate worktree directory.")
        options += ["--bind", parent, parent]
    options += metadata(at.common, writing)
    if owner_index:
        options += ["--bind", at.own, "/index"]
        env["GIT_INDEX_FILE"] = "/index/index"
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


@contextlib.contextmanager
def _ref_lock(path):
    with path.open("xb") as file:
        created = os.fstat(file.fileno())
        try:
            yield file
        finally:
            if owns(path, created):
                path.unlink()


def rollback_packed(repo, ref, since):
    """The sandbox cannot rename over a packed-refs file mount. Handle only
    a single, unchanged, fully packed ABEL branch under both Git lock files."""
    if not re.fullmatch(r"refs/heads/abel[/-][a-z0-9-]+", ref) or not OID.fullmatch(since):
        raise Unsafe("Unexpected rollback target.")
    repo = Path(repo).resolve(strict=True)
    at = layout(repo)
    if not at or at.own != at.common or at.top != repo:
        raise Unsafe("Cannot verify the original repository.")
    loose = at.common / ref
    packed = at.common / "packed-refs"
    if loose.parent.resolve() != loose.parent:
        raise Unsafe("Unsupported symbolic reference directory.")
    loose.parent.mkdir(exist_ok=True, parents=True)
    guard, lock = loose.with_name(loose.name + ".lock"), packed.with_name("packed-refs.lock")
    with _ref_lock(guard) as held, _ref_lock(lock) as stream:
        raw = regular(packed, 16 << 20)
        target = f"{since} {ref}\n".encode()
        lines = raw.splitlines(keepends=True)
        matches = [i for i, line in enumerate(lines) if line.endswith(f" {ref}\n".encode())]
        if (len(matches) != 1 or lines[matches[0]] != target
                or b"".join(lines[matches[0] + 1:matches[0] + 2]).startswith(b"^")):
            raise Unsafe("Packed branch changed during rollback.")
        del lines[matches[0]]
        stream.writelines(lines)
        stream.flush()
        os.fsync(stream.fileno())
        if (os.path.lexists(loose) or not owns(guard, os.fstat(held.fileno()))
                or not owns(lock, os.fstat(stream.fileno())) or regular(packed, 16 << 20) != raw):
            raise Unsafe("Branch or lock changed during rollback.")
        lock.replace(packed)


if __name__ == "__main__":
    # tmux cannot pass a seccomp descriptor. Open it in the shell's supervisor.
    fd = os.memfd_create("git-shell", flags=0)
    os.write(fd, offline())
    os.lseek(fd, 0, 0)
    from abel_core.git_runtime import account
    passwd = os.memfd_create("git-shell-passwd", flags=0)
    os.write(passwd, account("/tmp"))
    os.lseek(passwd, 0, 0)
    argv = [*base(), "--proc", "/proc", "--ro-bind-data", str(passwd), "/etc/passwd",
            "--seccomp", str(fd), *sys.argv[1:]]
    os.execv(argv[0], argv)
