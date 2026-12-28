"""Host-side supervisor for one interactive agent. Invoked with isolated Python (-I).

Bubblewrap builds a fresh filesystem, PID and network namespace. The only desktop
endpoint in it is the agents' Wayland display. No fallback to a host process.
"""
from __future__ import annotations

from contextlib import nullcontext
import fcntl
from ipaddress import IPv4Network
import json
import os
from pathlib import Path
import re
import secrets
import select
import signal
import socket
import subprocess
import sys
import threading
import time

from abel_core import agent_git, gitbox, git_upgrade, git_trust, git_state


# Keep guest paths independent of the host project's location under /home.
GUEST_HOME = "/var/lib/abel-agent"
# Reserve a virtual subnet in shared address space, away from common home LANs.
# slirp4netns assigns its DNS proxy the fourth address of the supplied network.
GUEST_NETWORK = IPv4Network("100.127.254.0/24")
NS_GET_USERNS = 0xB701  # linux/nsfs.h


# The hooks that tell ABEL what an agent is doing, as the owner's own config has them, but calling the guest's command
# (guest_hook.py): the private home starts empty. The relay adds which terminal they come from.
_STATES = (("UserPromptSubmit", "working"), ("PostToolUse", "working"), ("PermissionRequest", "waiting"), ("Stop", "done"),
           ("StopFailure", "error"), ("SessionEnd", "gone"))
_TOLD = {"SessionStart": [{"hooks": [{"type": "command", "command": "/opt/abel/bin/abel context", "timeout": 5}]}]}  # what it prints, the agent reads
CLAUDE_HOOKS = json.dumps({"hooks": _TOLD | {event: [{"hooks": [{"type": "command", "command": f"/opt/abel/bin/abel session {state}", "timeout": 5, "async": True}]}]
                                             for event, state in _STATES}})
CODEX_HOOKS = json.dumps({"hooks": _TOLD | {event: [{"hooks": [{"type": "command", "command": f"/opt/abel/bin/abel session {state} --source codex",
                                                                 "timeout": 3 if event == "SessionEnd" else 5}]}]  # Codex allows 3 s there
                                    for event, state in _STATES if event != "StopFailure"}}, indent=2) + "\n"
# Antigravity (its own docs/hooks.md): no hook says that it asks for an OK, and each must print JSON (guest_hook.py does).
AGY_HOOKS = {event: [{"type": "command", "command": f"/opt/abel/bin/abel {what} --source antigravity", "timeout": 5}]
             for event, what in (("SessionStart", "context"), ("PreInvocation", "session working"), ("Stop", "session done"))}


def _folder_in(home: Path, folders: tuple[str, ...]) -> int:
    """That folder of an agent's home, made if need be, opened. The agent owns that home, so nothing in it is
    followed: a link planted there must not make ABEL write a file of the owner's."""
    at = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for name in folders:
            try:
                os.mkdir(name, 0o700, dir_fd=at)
            except FileExistsError:
                pass
            inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=at)
            os.close(at)
            at = inner
    except BaseException:
        os.close(at)
        raise
    return at


def keep_image(home: Path, data: bytes, suffix: str) -> str:
    """A picture the owner pasted, in the agent's home: the sandbox has a clipboard of its own. Returns its path in there."""
    # shortcut: kept for good, as a conversation can be resumed; clear old ones when they take up room
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}.{suffix}"
    at = _folder_in(home, ("pasted",))
    try:
        with os.fdopen(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=at), "wb") as file:
            file.write(data)
    finally:
        os.close(at)
    return f"{GUEST_HOME}/pasted/{name}"


def _write_hooks(home: Path, folders: tuple[str, ...], text) -> None:
    """Writes hooks.json there, with what ``text`` makes of the old one."""
    at = _folder_in(home, folders)
    try:
        fd = os.open("hooks.json", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=at)
        with os.fdopen(fd, "r+", encoding="utf-8", errors="replace") as file:
            old = file.read(1_000_000)
            new = text(old)
            if old != new:  # the same text keeps the owner's trust in it
                file.seek(0)
                file.truncate()
                file.write(new)
    finally:
        os.close(at)


def codex_hooks(home: Path) -> None:
    """Codex reads hooks only from its home's hooks.json (the owner trusts them once in its /hooks)."""
    _write_hooks(home, (".codex",), lambda _: CODEX_HOOKS)


def agy_hooks(home: Path) -> None:
    """Antigravity's file holds hooks by name: ours is "abel", and those the owner added in its /hooks stay."""
    def text(old: str) -> str:
        try:
            hooks = json.loads(old or "{}")
        except (ValueError, RecursionError):
            hooks = {}
        return json.dumps((hooks if isinstance(hooks, dict) else {}) | {"abel": AGY_HOOKS}, indent=2) + "\n"

    _write_hooks(home, (".gemini", "config"), text)


def no_daemon(args: tuple[str, ...]) -> tuple[str, ...]:
    """Codex's background server would end with this sandbox and leave its files in the shared home: it runs without one."""
    at = 1 if args[:1] in (("resume",), ("fork",)) else 0
    return (*args[:at], "--no-daemon", *args[at:])


def _check_socket(path: Path) -> None:
    if path.is_symlink() or not path.is_socket() or path.stat().st_uid != os.getuid():
        raise ValueError("The private display is unavailable.")


def mounts(program: Path, folder: Path, home: Path, display: Path, hook: Path, repo: str, *,
           expected_commit: str | None = None) -> list[str]:
    """Only explicit host paths. Keep the worktree path valid for Git's absolute references."""
    _check_socket(display)
    if folder == Path("/") or not folder.is_dir() or home.is_symlink():
        raise ValueError("Invalid project or agent home.")
    args = ["--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--tmpfs", "/dev/shm", "--dir", "/run/guest", "--chmod", "0700", "/run/guest",
            "--ro-bind", str(display), "/run/guest/wayland-0",
            "--ro-bind", str(hook), "/run/guest/abel-notify.sock",
            "--ro-bind", str(Path(__file__).with_name("guest_hook.py")), "/opt/abel/bin/abel",
            "--bind", str(home), GUEST_HOME, "--bind", str(folder), str(folder), "--chdir", str(folder)]
    for item in ("ssl", "ca-certificates", "fonts", "nsswitch.conf", "localtime", "ld.so.cache", "hosts", "os-release"):
        source = Path("/etc") / item
        if source.exists():
            args += ["--ro-bind", str(source), str(source)]
    if not program.is_relative_to("/usr"):
        # A standalone executable, or the package directory of an npm or a standalone Codex installation.
        base = next((p for p in program.parents if (p / "codex-package.json").is_file()
                     or (p / "package.json").is_file() and p.parent.name.startswith("@")), program)
        args += ["--ro-bind", str(base), str(base)]
    if repo:
        if ".git" in folder.parts:
            raise ValueError("Cannot start inside Git metadata.")
        at = agent_git.prepare(folder, repo, os.environ.get("ABEL_GIT_BRANCH", ""), expected_commit=expected_commit)
        args += agent_git.mounts(at)
    else:
        args += protect_project(folder)
    return args


def protect_project(folder: Path) -> list[str]:
    """Protect the project's metadata, including initialized nested checkouts."""
    if ".git" in folder.parts or folder.resolve() != folder:
        raise ValueError("An agent cannot work inside Git metadata.")
    mounts = []

    def refuse(error):
        raise gitbox.Unsafe(f"Cannot inspect {error.filename!r} for Git directories. Check read and search permissions.") from error

    for directory, dirs, names in os.walk(folder, onerror=refuse):
        here = Path(directory)
        if "HEAD" in names and "objects" in dirs and "refs" in dirs:
            raise gitbox.Unsafe(f"Bare repository at {str(here)!r}. Select a folder without bare repositories, including fixtures.")
        if ".git" in dirs or ".git" in names:
            mark = here / ".git"
            if mark.is_symlink() or not (mark.is_dir() or mark.is_file()):
                raise gitbox.Unsafe(f"Unsupported Git link at {str(mark)!r}. Check the working folder.")
            if ".git" in dirs:
                dirs.remove(".git")
            mounts += ["--ro-bind", str(mark), str(mark)]
    return mounts


def git_setup() -> tuple[list[str], str]:
    """The owner's commit identity and global hooks, read-only: mounts, and a git config that names them. Nothing else of their
    git config goes in (it may hold credentials), nor what a hook reads elsewhere, such as a list of private strings: an agent
    could send that out. The owner's own push runs the hooks again, with everything."""
    settings = git_trust.read(Path.home(), Path.cwd())
    if settings.signing:
        raise gitbox.Unsafe("Global commit.gpgSign requires signing. Use a trusted signing environment for commits.")
    lines, args = [settings.identity], []
    hooks = settings.hooks
    if hooks != git_trust.DISABLED:
        lines += ["[core]", "\thooksPath = /etc/abel/git/hooks"]
        args += ["--ro-bind", str(hooks), "/etc/abel/git/hooks"]
        for helper in settings.helpers:
            args += ["--ro-bind", str(helper), f"/etc/abel/git/{helper.name}"]
    return args, "\n".join(lines) + "\n"


def git_env(shared):
    # Command scope takes precedence over a previously modified private config.
    return {"GIT_CONFIG_GLOBAL": "/etc/abel/git/config", "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.hooksPath", "GIT_CONFIG_VALUE_0": "/etc/abel/git/hooks" if shared else "/dev/null"}


def _relay(listener, notify, marker, launch):
    """Only forward state. The supervisor supplies identity, never guest-provided fields."""
    while True:
        try:
            conn, _ = listener.accept()
        except OSError:
            return
        with conn:
            try:
                conn.settimeout(1)
                with conn.makefile("rb") as stream:
                    report = json.loads(stream.readline(2048))
                event = {k: report[k] for k in ("event", "source", "id", "project")}
                event.update(type="session", agent=marker)
                if marker.startswith("t"):
                    event.update(terminal=marker, launch=launch)
                with socket.socket(socket.AF_UNIX) as host:
                    host.settimeout(2)
                    host.connect(str(notify))
                    host.sendall(json.dumps(event).encode() + b"\n")
                    conn.sendall(host.recv(1024))
            except (OSError, ValueError, KeyError, TypeError, RecursionError):
                continue


def _stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)


def _resized(group):
    try:
        os.killpg(group, signal.SIGWINCH)
    except OSError:
        pass  # it has not begun, and will read the size then, or it has ended


def _line(fd, *, info=False):
    poll = select.poll()
    poll.register(fd, select.POLLIN)
    deadline = time.monotonic() + 6
    data = b""
    while len(data) < 4096 and time.monotonic() < deadline:
        if not poll.poll(max(1, int((deadline - time.monotonic()) * 1000))):
            break
        chunk = os.read(fd, 4096)
        data += chunk
        if not chunk or not info or data.rstrip().endswith(b"}"):
            return data
    raise TimeoutError


def run(kind, slirp, repo, program, *args):
    if not re.fullmatch("[a-z][a-z0-9_-]{0,19}", kind):
        raise ValueError("Invalid agent")
    os.umask(0o077)
    marker = os.environ["ABEL_AGENT"]
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    screen = runtime / "abel-agents"
    display = Path(os.environ["WAYLAND_DISPLAY"])
    if display.parent != screen or not re.fullmatch(r"wayland-[0-9]{1,3}", display.name):
        raise ValueError("No isolated screen")
    home = Path(os.environ["ABEL_GUEST_HOME"]) / kind
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if kind == "codex":
        codex_hooks(home)
        args = no_daemon(args)
    elif kind == "claude":
        args = ("--settings", CLAUDE_HOOKS, *args)
    elif kind == "agy":
        agy_hooks(home)
    folder = Path.cwd()
    if checkout := gitbox.layout(folder):
        git_upgrade.check(checkout)
    state = home.parent.parent.resolve()
    if state.is_relative_to(folder) or folder == state / "worktrees" or (folder.is_relative_to(state) and not folder.is_relative_to(state / "worktrees")):
        raise ValueError("Do not expose ABEL state to agents.")
    trusted = [Path.home() / ".gitconfig", Path.home() / ".config/git"]
    for key in ("GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME"):
        if os.environ.get(key):
            trusted.append(Path(os.environ[key]).resolve())
    if any(path.is_relative_to(folder) or folder.is_relative_to(path) for path in trusted):
        raise ValueError("The agent folder overlaps trusted Git configuration.")
    hook = runtime / "abel" / f"hook-{os.getpid()}"
    executable = Path(program).resolve(strict=True)
    lease = git_state.exclusive(checkout) if repo and checkout and checkout.own != checkout.common else nullcontext()
    with lease, socket.socket(socket.AF_UNIX) as listener:
        expected = os.environ.get("ABEL_GIT_CHECKOUT")
        commit = os.environ.get("ABEL_GIT_COMMIT")
        if expected is not None or commit is not None:
            if (not repo or not checkout or checkout.own == checkout.common or checkout.top.parent != state / "worktrees"
                    or git_state.checkout_id(checkout) != expected or not os.environ.get("ABEL_GIT_BRANCH")
                    or not gitbox.OID.fullmatch(commit or "")):
                raise gitbox.Unsafe("The selected worktree changed before launch. Refresh the worktrees and choose again.")
        listener.bind(str(hook))
        try:
            listener.listen(4)
            threading.Thread(target=_relay, args=(listener, runtime / "abel-notify.sock", marker,
                             os.environ.get("ABEL_LAUNCH", "")), daemon=True).start()
            options = mounts(executable, folder, home, display, hook, repo, expected_commit=commit)
            if commit is not None:
                # The checkout lease excludes other ABEL sessions, but an owner Git writer can still advance HEAD.
                agent_git.check_start(checkout, os.environ["ABEL_GIT_BRANCH"], commit)
            code = _sandbox(options, slirp, marker, [str(executable), *args], display)
            if repo:
                try:
                    if not checkout or gitbox.layout(folder) != checkout:
                        raise gitbox.Unsafe("The agent checkout changed. Keep both copies.")
                    agent_git.sync(checkout)
                except (OSError, ValueError, TypeError, subprocess.SubprocessError) as exc:
                    reason = str(exc) if isinstance(exc, gitbox.Unsafe) else "Check Git locks and private state."
                    raise gitbox.Unsafe(f"{reason} From a trusted terminal run abel git-sync with {str(folder)!r}.") from None
            return code
        finally:
            hook.unlink(missing_ok=True)


def _session_git(options):
    if "/opt/abel/own-branch" in options or any(Path(arg).name == ".git" for arg in options):
        shared, config = git_setup()
    else:
        # A plain file session does not get the owner's Git identity or hook files.
        git_trust.read(Path.home(), Path.cwd(), file_only=True)
        shared, config = [], ""
        print("File-only session. No owner Git identity or global scanning hooks are available.", file=sys.stderr)
    return shared, config


def _sandbox(options, slirp, marker, command, display):
    shared, config = _session_git(options)
    identity = display.stat()
    env = {"GIT_DISCOVERY_ACROSS_FILESYSTEM": "1", "HOME": GUEST_HOME, "USER": "agent", "LANG": "C.UTF-8", "TERM": "tmux-256color",
           "PATH": "/opt/abel/bin:/usr/bin", "WAYLAND_DISPLAY": "wayland-0", "XDG_RUNTIME_DIR": "/run/guest",
           "XDG_SESSION_TYPE": "wayland", "MOZ_ENABLE_WAYLAND": "1", "ABEL_AGENT": marker}
    if marker.startswith("t"):
        env["ABEL_TERMINAL"] = marker
    dns = os.memfd_create("resolv")
    os.write(dns, f"nameserver {GUEST_NETWORK[3]}\n".encode("ascii"))
    os.lseek(dns, 0, 0)
    passwd = os.memfd_create("passwd")
    os.write(passwd, f"agent:x:{os.getuid()}:{os.getgid()}:Agent:{GUEST_HOME}:/bin/sh\n".encode())
    os.lseek(passwd, 0, 0)
    gitconfig = os.memfd_create("gitconfig")
    os.write(gitconfig, config.encode())
    os.lseek(gitconfig, 0, 0)
    env.update(git_env(shared))
    options = [*options, *shared, "--ro-bind-data", str(gitconfig), "/etc/abel/git/config"]
    exit_read, lifetime = os.pipe()
    info, publish = os.pipe()
    block, release = os.pipe()
    ready, signal_ready = os.pipe()
    child = network = None
    opened = {passwd, gitconfig, exit_read, lifetime, dns, info, publish, block, release, ready, signal_ready}
    try:
        # Keep the application behind a barrier until networking is in its own namespace.
        child = subprocess.Popen(["/usr/bin/bwrap", *options, "--ro-bind-data", str(passwd), "/etc/passwd", "--ro-bind-data", str(dns), "/etc/resolv.conf",
                                  "--info-fd", str(publish), "--block-fd", str(block), "--", *command],
                                 pass_fds=(publish, block, dns, passwd, gitconfig), env=env)
        os.close(publish)
        opened.remove(publish)
        pid = int(json.loads(_line(info, info=True))["child-pid"])
        # --new-session takes the terminal away from the agent: only this process is told of a new size, and passes it on.
        signal.signal(signal.SIGWINCH, lambda *_: _resized(pid))
        # bwrap moves on to a second user namespace, which has no rights over the network: name the one that owns it.
        net = os.open(f"/proc/{pid}/ns/net", os.O_RDONLY | os.O_CLOEXEC)
        opened.add(net)
        owner = fcntl.ioctl(net, NS_GET_USERNS)
        opened.add(owner)
        network = subprocess.Popen([slirp, "--configure", f"--cidr={GUEST_NETWORK}", "--disable-host-loopback", "--exit-fd", str(exit_read), "--ready-fd", str(signal_ready),
                                    f"--userns-path=/proc/self/fd/{owner}", "--netns-type=path", f"/proc/self/fd/{net}", "tap0"],
                                   pass_fds=(signal_ready, exit_read, net, owner), env={"PATH": "/usr/bin"},
                                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        os.close(signal_ready)
        opened.remove(signal_ready)
        if not _line(ready) or network.poll() is not None:
            raise OSError("Private network unavailable")
        os.write(release, b"1")
        while child.poll() is None:
            try:
                return child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                if identity is not None:
                    try:
                        same = os.path.samestat(identity, display.stat())
                    except OSError:
                        same = False
                    if not same:
                        print("ABEL lost this private display. Restart this agent to open new windows.", file=sys.stderr)
                        identity = None
                if network.poll() is not None:
                    raise OSError("Private network stopped")
        return child.returncode
    finally:
        signal.signal(signal.SIGWINCH, signal.SIG_DFL)
        if child is not None:
            _stop(child)
        if network is not None:
            _stop(network)
        for fd in opened:
            os.close(fd)


if __name__ == "__main__":
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(1))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    try:
        sys.exit(run(*sys.argv[1:]))
    except gitbox.Unsafe as error:
        print(f"Protected Git stopped. {error}", file=sys.stderr)
        sys.exit(1)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        print(f"ABEL could not start or maintain the isolated agent ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
