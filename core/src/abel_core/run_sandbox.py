"""Disposable Linux x86-64 Python cell for the D fixture. No ambient runtime mounts."""

from __future__ import annotations

import fcntl
import json
import os
import selectors
import signal
import struct
import subprocess
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Literal

from abel_core.desk_store import DeskError
from abel_core.run_inputs import Input, Token
from abel_core.run_state import digest, require
from abel_core.run_storage import sha

ENV = {"LC_ALL": "C.UTF-8", "HOME": "/scratch/home", "TMPDIR": "/scratch", "PWD": "/scratch"}
ARGV = ("/usr/bin/python3.14", "-ISB", "/input/start.py")
BWRAP = "/usr/bin/bwrap"
WALL_MS = 2000
OUTPUT = 32 << 10
DISK = 1 << 20
# Only this bootstrap and the selected program cross the boundary. The owner
# harness (including the expected values) remains in the parent.
START = b"""import os, resource as r
if os.getuid() == 0 or os.getpid() != 1 or os.getcwd() != "/scratch":
    raise SystemExit(90)
for key, n in [(r.RLIMIT_AS, 96<<20), (r.RLIMIT_CPU, 1), (r.RLIMIT_FSIZE, 1<<20),
               (r.RLIMIT_CORE, 0), (r.RLIMIT_NOFILE, 32), (r.RLIMIT_NPROC, 1)]:
    r.setrlimit(key, (n,n))
    if r.getrlimit(key) != (n,n):
        raise SystemExit(91)
with open("/input/main.py", "rb") as f:
    code = compile(f.read(), "/input/main.py", "exec")
exec(code, {"__name__":"__main__"})
"""
# A small, explicit CPython distribution. No site packages, helper binaries,
# device nodes, procfs, login files or directory bind of the system library.
LIB = "/usr/lib/python3.14/"
RUNTIME = (
    ARGV[0], "/usr/lib/libpython3.14.so.1.0", "/usr/lib/libc.so.6", "/usr/lib/libm.so.6",
    "/usr/lib/ld-linux-x86-64.so.2",
    *(LIB + name + ".py" for name in (
        "os", "encodings/__init__", "encodings/aliases", "encodings/utf_8", "encodings/ascii",
        "encodings/latin_1", "json/__init__", "json/decoder", "json/encoder", "json/scanner",
        "enum", "types", "copyreg", "functools", "collections/__init__", "keyword", "operator",
        "reprlib", "re/__init__", "re/_compiler", "re/_casefix", "re/_constants", "re/_parser")),
    *(LIB + "lib-dynload/" + name + ".cpython-314-x86_64-linux-gnu.so"
      for name in ("resource", "_json", "_socket")),
)


def _filter():
    """Only one task. In particular no clone, fork, socket, io_uring, signal or namespace calls."""
    # seccomp_data.arch then .nr. Unknown ABI (including x32 syscall numbers)
    # and disallowed calls kill the process, so catching an exception cannot pass.
    kill = (6, 0, 0, 0x80000000)
    rules = [(0x20, 0, 0, 4), (0x15, 1, 0, 0xC000003E), kill, (0x20, 0, 0, 0)]
    for nr in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 19, 20, 21, 23,
               25, 28, 35, 39, 59, 60, 63, 72, 78, 79, 89, 99, 102, 104, 107, 108, 131, 137,
               138, 158, 186, 202, 204, 217, 218, 219, 228, 229, 230, 231, 257, 262, 267, 273,
               302, 318, 332, 334):
        rules += [(0x15, 0, 1, nr), (6, 0, 0, 0x7fff0000)]
    return b"".join(struct.pack("HBBI", *rule) for rule in [*rules, kill])


def toolchain():
    require(os.uname().machine == "x86_64" and os.getuid() != 0, "isolation")
    try:
        return digest({path: sha(Path(path).read_bytes()) for path in (BWRAP, *RUNTIME)})
    except OSError:
        raise DeskError("dependency", "Offline runtime unavailable.") from None


class Runtime(Input):
    executable: Literal["/usr/bin/python3.14"] = ARGV[0]
    argv: tuple[str, ...] = ARGV
    cwd: Literal["."] = "."
    toolchain: Token
    environment: Token
    bootstrap: Token
    seccomp: Token
    disk: int = DISK
    output: int = OUTPUT
    wall_ms: int = WALL_MS


def pins():
    return Runtime(toolchain=toolchain(), environment=digest(ENV), bootstrap=sha(START),
                   seccomp=sha(_filter()), argv=ARGV, disk=DISK, output=OUTPUT, wall_ms=WALL_MS)


def _fd(stack, data=None):
    fd = os.memfd_create("fixture", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
    stack.callback(os.close, fd)
    if data is not None:
        require(os.write(fd, data) == len(data), "short_write")
        os.lseek(fd, 0, 0)
        fcntl.fcntl(fd, fcntl.F_ADD_SEALS, fcntl.F_SEAL_WRITE | fcntl.F_SEAL_SHRINK
                    | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SEAL)
    return fd


def _drain(proc, status, cancelled):
    end = time.monotonic() + WALL_MS / 1000
    out, err = bytearray(), bytearray()
    problem = None
    with selectors.DefaultSelector() as streams:
        streams.register(proc.stdout, selectors.EVENT_READ, out)
        streams.register(proc.stderr, selectors.EVENT_READ, err)
        while streams.get_map() or proc.poll() is None:
            if cancelled():
                problem = "cancelled"
            if time.monotonic() >= end:
                problem = "timeout"
            if problem:
                break
            for key, _ in streams.select(0.025):
                chunk = os.read(key.fd, min(8192, OUTPUT + 1 - len(out) - len(err)))
                if not chunk:
                    streams.unregister(key.fd)
                key.data.extend(chunk)
                if len(out) + len(err) > OUTPUT:
                    problem = "flood"
                    break
    if problem and proc.poll() is None:
        # Keep the supervisor alive to reap PID 1 and prove termination. Never
        # signal a numeric PID obtained from the guest or from stale history.
        first = os.pread(status, 4096, 0).splitlines()
        if first:
            pid = json.loads(first[0])["child-pid"]
            try:
                fd = os.pidfd_open(pid)
                try:
                    require(os.getpgid(pid) == proc.pid and os.getsid(pid) == proc.pid, "death_unknown")
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
                finally:
                    os.close(fd)
            except ProcessLookupError:
                pass
    code = proc.wait(timeout=1)
    records = os.pread(status, 4096, 0).splitlines()
    require(len(records) == 2 and json.loads(records[1])["exit-code"] == code, "isolation")
    info = json.loads(records[0])
    for name in ("pid", "net", "mnt", "ipc"):
        require(info[name + "-namespace"] != os.stat("/proc/self/ns/" + name).st_ino, "isolation")
    try:
        os.killpg(proc.pid, 0)
    except ProcessLookupError:
        pass
    else:
        require(False, "death_unknown")
    return bytes(out[:OUTPUT]), bytes(err), code, problem


def execute(program: bytes, data: bytes, expected, cancelled=lambda: False):
    """Only the fixed profile calls this. Return output to the trusted parser alone."""
    require(pins() == expected and len(program) <= 65536 and len(data) <= 81920, "profile_changed")
    started = time.time_ns()
    with ExitStack() as stack:
        try:
            status = _fd(stack)
            seccomp = _fd(stack, _filter())
            fds = [seccomp, status]
            cmd = [BWRAP, "--unshare-all", "--as-pid-1", "--die-with-parent", "--cap-drop", "ALL",
                   "--json-status-fd", str(status), "--seccomp", str(seccomp),
                   "--symlink", "usr/lib", "/lib64", "--symlink", "usr/lib", "/lib",
                   "--size", str(DISK), "--tmpfs", "/scratch", "--dir", ENV["HOME"]]
            for path in RUNTIME:
                cmd += ["--ro-bind", path, path]
            for name, body in (("start", START), ("main", program)):
                fds.append(_fd(stack, body))
                cmd += ["--ro-bind-data", str(fds[-1]), "/input/" + name + ".py"]
            cmd += ["--remount-ro", "/", "--chdir", "/scratch", "--", *ARGV]
            require(not cancelled(), "cancelled")
            proc = subprocess.Popen(cmd, cwd="/", env=ENV, start_new_session=True, pass_fds=fds,
                                    stdin=_fd(stack, data), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            try:
                out, err, code, problem = _drain(proc, status, cancelled)
            finally:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    proc.wait(timeout=1)
                proc.stdout.close()
                proc.stderr.close()
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
            raise DeskError("death_unknown", "Cannot establish sandbox exit.") from None
    record = dict(started=started, ended=time.time_ns(), argv=cmd, pins=expected.model_dump(), program=sha(program),
                  input=sha(data), exit=code, signal=code - 128 if code > 128 else None,
                  problem=problem or ("execution" if code or err else None),
                  output_digest=digest([sha(out), sha(err)]), bytes=len(out) + len(err), exited=True)
    return out, record
