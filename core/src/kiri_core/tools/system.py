"""Knowing this PC: the system map (how it is set up) and live status (how it is doing).

``system_map`` reads a folder of Markdown documents that describe the machine: an overview,
one document per area (audio, network, packages, ...), generated facts, known problems and
the history of changes. The folder is named in the local policy file.

It is one narrow exception to the path rules: the map may live somewhere the permission
engine denies (it does on the owner's machine), so this tool does not use the general
file tools. Instead it is confined to that one folder and to a fixed set of documents:
the overview, ``references/*.md``, ``generated/*.md``, the open issues and the changelog.
No scripts, no state, no ``.git``, no symlinks, nothing reached through ``..``. Everything
else in that place stays denied to every other tool.

What the map says is about this one machine, so its results are **local-only**: once the
map was used, the conversation cannot be sent to a cloud brain by the model.

``system_status`` reports live numbers (memory, disk space, load, uptime, GPU memory)
from ``/proc`` and the standard library; the only program it runs is ``nvidia-smi``.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import stat
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from kiri_core.permissions import MAX_PATH_CHARS, Policy
from kiri_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult

_FIND_SCAN_BYTES = 2 * 1024 * 1024
_TOP_LEVEL = (("overview", "SKILL.md"), ("open-issues", "OPEN-ISSUES.md"), ("changelog", "CHANGELOG.md"))


class SystemMapParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    topic: str = Field(default="", max_length=80, description="A topic name, e.g. 'audio' or 'facts/services'. Leave empty to list the topics.")
    find: str = Field(default="", max_length=100, description="Optional: return only the lines of that topic that contain this text.")


class SystemMap(Tool):
    """Look up how this PC is set up: hardware, boot and disks, the desktop, audio, network, installed
    packages, services, known problems and the history of changes. Call it with no topic first to see
    which topics exist, then with a topic to read it. Use it for questions about this machine instead
    of guessing; it describes the setup, it cannot change it.
    """

    name = "system_map"
    level = PermissionLevel.READ
    Params = SystemMapParams

    def __init__(self, policy: Policy) -> None:
        self.policy = policy

    def run(self, params: SystemMapParams) -> ToolResult:
        topics = self._topics()
        wanted = params.topic.strip().casefold()
        if not wanted:
            index = [{"topic": name, "title": _title(path)} for name, path in topics.items()]
            return ToolResult(data={"topics": index}, audit={"topics": len(index)})
        path = topics.get(wanted)
        if path is None:
            raise ToolError("not_found", f"There is no topic called that. Topics: {', '.join(topics)}.")
        limit = self.policy.max_read_bytes
        text = _read(path, _FIND_SCAN_BYTES if params.find else limit + 1)
        if params.find:
            needle = params.find.casefold()
            text = "\n".join(line for line in text.splitlines() if needle in line.casefold())
        raw = text.encode("utf-8")
        truncated = len(raw) > limit
        if truncated:
            text = raw[:limit].decode("utf-8", errors="ignore")
        return ToolResult(
            data={"topic": wanted, "content": text, "truncated": truncated},
            audit={"topic": wanted, "bytes": min(len(raw), limit), "truncated": truncated, "filtered": bool(params.find)},
            local_only=True,
        )

    def _topics(self) -> dict[str, Path]:
        """Topic name -> document, for the fixed set of documents this tool may read."""
        if self.policy.system_map is None or not self.policy.system_map.is_dir():
            raise ToolError("not_found", "The system map folder is not there.")
        root = self.policy.system_map.resolve()
        candidates = [(name, root / file) for name, file in _TOP_LEVEL]
        candidates += [(p.stem.casefold(), p) for p in sorted((root / "references").glob("*.md"))]
        candidates += [(f"facts/{p.stem.casefold()}", p) for p in sorted((root / "generated").glob("*.md"))]
        topics: dict[str, Path] = {}
        for name, path in candidates:
            # A real file inside the map: a symlink could point anywhere, so it is not a document.
            if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root):
                continue
            topics.setdefault(name, path)
        return topics


def _read(path: Path, limit: int) -> str:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        raise ToolError("not_found", "That topic could not be read.") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ToolError("not_found", "That topic could not be read.")
        chunks, total = [], 0
        while total < limit:
            chunk = os.read(fd, min(65536, limit - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    finally:
        os.close(fd)
    return b"".join(chunks).decode("utf-8", errors="replace")


def _title(path: Path) -> str:
    try:
        for line in _read(path, 2048).splitlines():
            if line.strip():
                return line.strip().lstrip("# ").strip()[:120]
    except ToolError:
        pass
    return ""


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SystemStatus(Tool):
    """Report how this PC is doing right now: memory in use, free disk space, load, uptime and GPU
    memory. Use it for questions like "how much disk space do I have left?" or "is my RAM full?".
    """

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "system_status"
    level = PermissionLevel.READ
    Params = NoParams

    def __init__(self, policy: Policy) -> None:
        self.policy = policy

    def run(self, params: NoParams) -> ToolResult:
        data: dict = {"kernel": platform.release(), "load": [round(x, 2) for x in os.getloadavg()]}
        try:
            data["uptime_hours"] = round(float(Path("/proc/uptime").read_text().split()[0]) / 3600, 1)
            meminfo = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
            total, available = (int(meminfo[k].split()[0]) / 1024 / 1024 for k in ("MemTotal", "MemAvailable"))
            data["memory"] = {"total_gb": round(total, 1), "available_gb": round(available, 1),
                              "used_percent": round(100 * (total - available) / total)}  # fmt: skip
        except (OSError, KeyError, ValueError, IndexError, ZeroDivisionError):
            raise ToolError("io_error", "The system's status could not be read.") from None
        data["disks"], seen = [], set()
        for label, mount in (("/", Path("/")), ("~ (home)", self.policy.home)):
            try:
                device, usage = os.stat(mount).st_dev, shutil.disk_usage(mount)
            except OSError:
                continue
            # Btrfs subvolumes have their own device numbers but share one pool of space: list it once.
            if device not in seen and (usage.total, usage.free) not in seen:
                seen.update({device, (usage.total, usage.free)})
                data["disks"].append({"where": label, "total_gb": round(usage.total / 1e9, 1),
                                      "free_gb": round(usage.free / 1e9, 1),
                                      "used_percent": round(100 * usage.used / usage.total)})  # fmt: skip
        gpus = _gpus()
        if gpus:
            data["gpus"] = gpus
        return ToolResult(data=data, audit={"disks": len(data["disks"]), "gpus": len(gpus)})


def _gpus() -> list[dict]:
    binary = shutil.which("nvidia-smi", path="/usr/bin:/bin")
    if not binary:
        return []
    try:
        done = subprocess.run(
            [binary, "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader,nounits"],
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}, capture_output=True, text=True, timeout=5,
            stdin=subprocess.DEVNULL,
        )  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return []
    gpus = []
    for line in done.stdout.splitlines() if done.returncode == 0 else []:
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit() and int(parts[2]) > 0:
            gpus.append({"name": parts[0], "memory_used_gb": round(int(parts[1]) / 1024, 1),
                         "memory_total_gb": round(int(parts[2]) / 1024, 1)})  # fmt: skip
    return gpus


# --- what takes up the disk --------------------------------------------------------------------

MAX_DISK_ENTRIES = 15
MAX_DEPTH = 64
_Word = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[^/\x00]+$")]


class DiskUsageParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    folder: str = Field(min_length=1, max_length=MAX_PATH_CHARS,
                        description="The folder to measure, e.g. '~' or '~/Documents'.")  # fmt: skip
    exclude: list[_Word] = Field(
        default_factory=list, max_length=8,
        description="Words to leave out: any folder or file whose name contains one of them is not counted, "
                    "however deep it is. E.g. ['steam'] to ignore Steam and its games.",
    )  # fmt: skip


@dataclass
class _Scan:
    device: int
    deadline: float
    exclude: tuple[str, ...]
    left_out: int = 0
    private: int = 0
    unreadable: int = 0
    other_filesystems: int = 0
    timed_out: bool = False
    children: list = field(default_factory=list)


def _human(size: int) -> str:
    for unit, factor in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if size >= factor:
            return f"{size / factor:.1f} {unit}"
    return f"{size} bytes"


class DiskUsage(Tool):
    """Show what takes up the disk space in a folder: its sub-folders and files, biggest first, with
    their sizes and, for each big sub-folder, what is biggest inside it.

    Use it for "what is using my disk?" or "which folder is the biggest?". To look deeper, call it
    again on the biggest folder. Use `exclude` to leave things out, e.g. exclude=["steam"] when the
    user says "not counting Steam and its games". Private folders are not measured.
    """

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "disk_usage"
    level = PermissionLevel.READ
    Params = DiskUsageParams

    def __init__(self, policy: Policy, time_limit_s: float = 20.0) -> None:
        self.policy = policy
        self.time_limit_s = time_limit_s

    def run(self, params: DiskUsageParams) -> ToolResult:
        from kiri_core.tools.files import _open_checked  # the same checked, link-safe open as list_dir

        fd, real = _open_checked(self.policy, params.folder, directory=True)
        scan = _Scan(device=os.fstat(fd).st_dev, deadline=time.monotonic() + self.time_limit_s,
                     exclude=tuple(dict.fromkeys(word.casefold() for word in params.exclude)))  # fmt: skip
        self._private = self.policy.private_matcher()
        try:
            top: list[tuple[str, str, int, tuple[str, int] | None]] = []
            total = self._measure(fd, str(real), 0, scan, top)
        finally:
            os.close(fd)
        top.sort(key=lambda entry: (-entry[2], entry[0].casefold()))
        entries = []
        for name, kind, size, inside in top[:MAX_DISK_ENTRIES]:
            entry = {"name": name, "type": kind, "size": _human(size), "bytes": size, "path": str(real / name)}
            if inside is not None:
                entry["biggest_inside"] = {"name": inside[0], "size": _human(inside[1])}
            entries.append(entry)
        data = {
            "folder": str(real), "total": _human(total), "total_bytes": total, "entries": entries,
            "truncated": len(top) > len(entries), "excluded": list(scan.exclude), "left_out": scan.left_out,
            "private_skipped": scan.private, "unreadable": scan.unreadable,
            "other_filesystems_skipped": scan.other_filesystems, "timed_out": scan.timed_out,
        }  # fmt: skip
        if scan.timed_out:
            data["note"] = "This took too long, so the sizes are incomplete. Try a smaller folder."
        # Sizes and counts only: the names of the user's files do not go into the audit log.
        audit = {"folder": str(real), "entries": len(top), "total_bytes": total, "excluded": len(scan.exclude),
                 "timed_out": scan.timed_out}  # fmt: skip
        return ToolResult(data=data, audit=audit)

    def _measure(self, fd: int, path: str, depth: int, scan: _Scan, collect: list | None) -> int:
        """The bytes inside the open folder ``fd``. Links are never followed, other file systems and
        private or excluded entries are skipped. With ``collect``, every child is recorded in it."""
        total = 0
        try:
            entries = os.scandir(fd)
        except OSError:
            scan.unreadable += 1
            return 0
        with entries:
            for entry in entries:
                if time.monotonic() > scan.deadline:
                    scan.timed_out = True
                    break
                name = entry.name
                if any(word in name.casefold() for word in scan.exclude):
                    scan.left_out += 1
                    continue
                if self._private(path, name):
                    scan.private += 1
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    continue  # vanished while measuring
                kind, size, inside = "file", info.st_size, None
                if stat.S_ISLNK(info.st_mode):
                    kind = "symlink"  # the link itself, never what it points to
                elif stat.S_ISDIR(info.st_mode):
                    kind = "folder"
                    if info.st_dev != scan.device:
                        scan.other_filesystems += 1  # another disk or volume mounted here
                        size = 0
                    elif depth >= MAX_DEPTH:
                        size = 0
                    else:
                        try:
                            child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=fd)
                        except OSError:
                            scan.unreadable += 1
                            size = 0
                        else:
                            try:
                                # Children are recorded for the folder asked about and one level below it only.
                                grandchildren: list | None = [] if collect is not None and depth == 0 else None
                                size = self._measure(child, f"{path}/{name}", depth + 1, scan, grandchildren)
                            finally:
                                os.close(child)
                            if grandchildren:
                                biggest = max(grandchildren, key=lambda g: g[2])
                                inside = (biggest[0], biggest[2])
                total += size
                if collect is not None:
                    collect.append((name, kind, size, inside))
        return total


# --- which apps use the most ---------------------------------------------------------------------

MAX_APPS = 10
_INTERPRETER = re.compile(r"^(python|node|bash|sh|zsh|fish|ruby|perl|deno|bun|java|lua)[\d.]*$")
_PAGE = os.sysconf("SC_PAGE_SIZE")
_TICKS = os.sysconf("SC_CLK_TCK")


class TopAppsParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    by: Literal["memory", "cpu", "gpu_memory"] = Field(
        default="memory", description="What to sort by: 'memory' (RAM), 'cpu' or 'gpu_memory' (video memory).")


def _plain(name: str) -> str:
    """A process name that is safe to show: printable characters only, not too long."""
    return "".join(c for c in name if c.isprintable())[:60].strip() or "?"


def _nvidia_processes() -> dict[int, int]:
    """Video memory per process id in bytes, from ``nvidia-smi``. Empty when there is none."""
    binary = shutil.which("nvidia-smi", path="/usr/bin:/bin")
    if not binary:
        return {}
    try:
        done = subprocess.run([binary, "pmon", "-c", "1", "-s", "m"], env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                              capture_output=True, text=True, timeout=5, stdin=subprocess.DEVNULL)  # fmt: skip
    except (OSError, subprocess.TimeoutExpired):
        return {}
    used: dict[int, int] = {}
    for line in done.stdout.splitlines() if done.returncode == 0 else []:
        parts = line.split()
        if len(parts) >= 4 and parts[1].isdigit() and parts[3].isdigit():
            used[int(parts[1])] = used.get(int(parts[1]), 0) + int(parts[3]) * 1024 * 1024
    return used


class TopApps(Tool):
    """Show which running apps use the most of this PC right now: memory (RAM), CPU and video memory
    (GPU), biggest first. The processes of one program are added up into one app.

    Use it for "what is using my resources?", "which app uses the most RAM?" or "what is slowing
    my PC down?". `by` chooses what to sort by; `biggest` in the result names the top app of each kind.
    """

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "top_apps"
    level = PermissionLevel.READ
    Params = TopAppsParams

    def __init__(self, policy: Policy, proc: Path = Path("/proc"), sample_s: float = 0.5,
                 sleep: Callable[[float], None] = time.sleep,
                 gpu_memory: Callable[[], dict[int, int]] = _nvidia_processes) -> None:  # fmt: skip
        self.policy = policy
        self.proc = proc
        self.sample_s = sample_s
        self.sleep = sleep
        self.gpu_memory = gpu_memory

    def _ticks(self, pid: str) -> tuple[str, int] | None:
        """(short name, CPU ticks used so far) of a process, or None when it is gone."""
        try:
            before, _, after = (self.proc / pid / "stat").read_text().rpartition(")")
            fields = after.split()
            return before.partition("(")[2], int(fields[11]) + int(fields[12])
        except (OSError, ValueError, IndexError):
            return None

    def _memory(self, pid: str) -> int:
        """Bytes of RAM: the process's fair share of shared pages when that can be read, else all it maps."""
        try:
            for line in (self.proc / pid / "smaps_rollup").read_text().splitlines():
                if line.startswith("Pss:"):
                    return int(line.split()[1]) * 1024
        except (OSError, ValueError, IndexError):
            pass
        try:
            return int((self.proc / pid / "statm").read_text().split()[1]) * _PAGE
        except (OSError, ValueError, IndexError):
            return 0

    def _app(self, pid: str, short: str) -> str:
        """The app a process belongs to: its program's file name. Never its arguments, which can
        hold anything (a token on a command line, for example): for a script only the script's or
        module's own name is added."""
        try:
            program = os.path.basename(os.readlink(self.proc / pid / "exe")).removesuffix(" (deleted)")
        except OSError:
            return _plain(short)  # another user's process: only its short name is visible
        interpreter = _INTERPRETER.match(program)
        if not interpreter:
            return _plain(program)
        try:
            arguments = (self.proc / pid / "cmdline").read_bytes().decode("utf-8", "replace").split("\0")[1:]
        except OSError:
            arguments = []
        what = ""
        for i, argument in enumerate(arguments):
            if argument == "-m" and i + 1 < len(arguments):
                what = arguments[i + 1]
                break
            if argument == "-c":
                break  # code on the command line is not a name
            if argument and not argument.startswith("-"):
                what = os.path.basename(argument)
                break
        return _plain(f"{interpreter.group(1)} ({what})") if what else interpreter.group(1)

    def run(self, params: TopAppsParams) -> ToolResult:
        try:
            pids = [entry.name for entry in os.scandir(self.proc) if entry.name.isdigit()]
        except OSError:
            raise ToolError("io_error", "The list of running programs could not be read.") from None
        apps: dict[str, dict] = {}
        owner: dict[str, str] = {}
        first: dict[str, int] = {}
        for pid in pids:
            seen = self._ticks(pid)
            if seen is None:
                continue
            name = self._app(pid, seen[0])
            app = apps.setdefault(name, {"name": name, "processes": 0, "memory_bytes": 0, "ticks": 0, "gpu_memory_bytes": 0})
            app["processes"] += 1
            app["memory_bytes"] += self._memory(pid)
            owner[pid], first[pid] = name, seen[1]

        started = time.monotonic()
        self.sleep(self.sample_s)  # CPU use is a rate: look twice, a moment apart
        elapsed = max(time.monotonic() - started, self.sample_s, 0.001)
        for pid, name in owner.items():
            again = self._ticks(pid)
            if again is not None:
                apps[name]["ticks"] += max(again[1] - first[pid], 0)
        for pid, used in self.gpu_memory().items():
            if str(pid) in owner:
                apps[owner[str(pid)]]["gpu_memory_bytes"] += used

        rows = []
        for app in apps.values():
            row = {"name": app["name"], "processes": app["processes"], "memory": _human(app["memory_bytes"]),
                   "memory_bytes": app["memory_bytes"], "cpu_percent": round(100 * app["ticks"] / _TICKS / elapsed, 1)}  # fmt: skip
            if app["gpu_memory_bytes"]:
                row |= {"gpu_memory": _human(app["gpu_memory_bytes"]), "gpu_memory_bytes": app["gpu_memory_bytes"]}
            rows.append(row)
        key = {"memory": "memory_bytes", "cpu": "cpu_percent", "gpu_memory": "gpu_memory_bytes"}
        rows.sort(key=lambda row: (-row.get(key[params.by], 0), row["name"].casefold()))
        biggest = {}
        for kind, field_name in key.items():
            top = max(rows, key=lambda row: row.get(field_name, 0), default=None)
            biggest[kind] = top["name"] if top and top.get(field_name, 0) > 0 else None
        data: dict = {"by": params.by, "apps": rows[:MAX_APPS], "biggest": biggest, "processes": len(owner),
                      "truncated": len(rows) > MAX_APPS, "cpu_cores": os.cpu_count() or 1,
                      "note": "cpu_percent is of one core: 100 means one core fully busy."}  # fmt: skip
        try:
            meminfo = dict(line.split(":", 1) for line in (self.proc / "meminfo").read_text().splitlines() if ":" in line)
            data["memory_total"] = _human(int(meminfo["MemTotal"].split()[0]) * 1024)
            data["memory_available"] = _human(int(meminfo["MemAvailable"].split()[0]) * 1024)
        except (OSError, KeyError, ValueError, IndexError):
            pass
        # Numbers only: what the user is running does not go into the audit log.
        return ToolResult(data=data, audit={"by": params.by, "apps": len(rows), "processes": len(owner)})
