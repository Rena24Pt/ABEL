"""The agents' screen: a sway with no monitor, where the windows that coding agents open appear instead of on the owner's.

The core starts it when an agent needs it and stops it a minute after the last agent has ended. Agents reach it through
a single Wayland socket in the guest. The private compositor folder holds its sockets and an ``env``
file that sway's configuration writes once it runs, so that the core learns the names it picked.
"""

import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from abel_core import markers
from abel_core.desk_store import DeskError

NAMES = ("WAYLAND_DISPLAY", "DISPLAY", "SWAYSOCK")
IDLE_S = 60.0  # it stops this long after the last agent ended
_WAYLAND = re.compile(r"wayland-[0-9]{1,3}")
_SWAYSOCK = re.compile(r"sway-ipc\.[0-9]{1,10}\.[0-9]{1,10}\.sock")
_DISPLAY = re.compile(r"(:[0-9]{1,3})?")

# Fixed geometry for the private viewer. Only Wayland applications are supported.
CONFIG = """output HEADLESS-1 resolution 1280x720
xwayland disable
workspace_layout default
focus_follows_mouse no
floating_modifier Mod1
bindsym Mod1+space floating toggle
bindsym Mod1+f fullscreen toggle
default_border pixel 2
exec sh -c 'printf "WAYLAND_DISPLAY=%s\\nDISPLAY=%s\\nSWAYSOCK=%s\\n" "$WAYLAND_DISPLAY" "$DISPLAY" "$SWAYSOCK" > "$XDG_RUNTIME_DIR/env.tmp" && mv "$XDG_RUNTIME_DIR/env.tmp" "$XDG_RUNTIME_DIR/env"'
"""


def _start_sway(folder: Path, config: Path) -> subprocess.Popen:
    from abel_core.bridge import isolated_server

    program = shutil.which("sway")
    if program is None:
        raise FileNotFoundError("sway")
    keep = {key: os.environ[key] for key in ("HOME", "PATH", "USER", "LANG") if key in os.environ}  # never the owner's display
    env = {**keep, "HOME": str(folder), "XDG_RUNTIME_DIR": str(folder), "WLR_BACKENDS": "headless", "WLR_RENDERER": "pixman", "WLR_LIBINPUT_NO_DEVICES": "1"}
    # its complaints (it logs errors only) go to the core's own log: `journalctl --user -u abel-core`
    return subprocess.Popen([*isolated_server(folder, compositor=True), "--", program, "-c", str(config)], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=None, start_new_session=True)


def hyprland_paths(environ: Mapping[str, str] = os.environ) -> list[Path]:
    """Hyprland's folder of sockets and its Wayland socket, as this process sees them: what an agent's sandbox covers."""
    runtime = environ.get("XDG_RUNTIME_DIR", "")
    if not os.path.isabs(runtime):
        return []
    found = [Path(runtime) / "hypr"]
    display = environ.get("WAYLAND_DISPLAY", "")
    if _WAYLAND.fullmatch(display):
        found.append(Path(runtime) / display)
    return [path for path in found if path.exists()]


class Screen:
    def __init__(self, folder: Path, start: Callable[[Path, Path], subprocess.Popen] = _start_sway, now: Callable[[], float] = time.monotonic,
                 wait: float = 5.0, every: float = 15.0) -> None:  # fmt: skip
        self.folder = folder
        self._start, self._now, self._wait, self._every = start, now, wait, every
        self.tick: Callable[[], None] | None = None  # while it runs, called every so often: the desk looks, and settles it
        self._process: subprocess.Popen | None = None
        self._told: dict[str, str] = {}
        self._outside: set[int] = set()  # the pids of agents started outside ABEL that asked for it
        self._idle_since: float | None = None
        self._failed_at: float | None = None  # its last start failed then: not tried again at every look
        self._lock = threading.Lock()

    def alive(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def display(self) -> str | None:
        """Its Wayland socket while it runs, checked: what the window's pictures are taken from."""
        with self._lock:
            return self._told.get("WAYLAND_DISPLAY") if self.alive() else None

    def socket(self) -> str | None:
        """Its IPC socket while it runs, for the window list; it is not started for this."""
        with self._lock:
            return self._told.get("SWAYSOCK") if self.alive() else None

    def need(self, agent: str = "") -> dict[str, str]:
        """Start it if it does not run, and say how to reach it. ``agent``: the marker of an outside agent, kept on while it lives."""
        with self._lock:
            if markers.valid(agent) and agent.startswith("pid:"):
                self._outside.add(int(agent[4:]))
            self._idle_since = None
            if not self.alive():
                if self._failed_at is not None and self._now() - self._failed_at < IDLE_S:  # each try can take seconds, under the desk's lock
                    raise DeskError("no_screen", "The agents' screen could not start a moment ago: is sway installed?")
                self._told = self._started()
            return dict(self._told)

    def for_agents(self) -> dict[str, str]:
        """What an agent's environment gets. No screen: no display at all, so that its windows fail instead of opening on the owner's."""
        try:
            told = self.need()
        except DeskError:
            told = dict.fromkeys(NAMES, "")
        return {**told, "HYPRLAND_INSTANCE_SIGNATURE": ""}

    def settle(self, agents_running: bool) -> None:
        """From the desk's looks: stop it a minute after the last agent ended."""
        with self._lock:
            self._outside = {pid for pid in self._outside if Path(f"/proc/{pid}").exists()}
            if (agents_running or self._outside) and not self.alive() and (self._failed_at is None or self._now() - self._failed_at >= IDLE_S):
                try:  # agents run without their screen: the core was restarted, or the screen died
                    self._told = self._started()
                except DeskError:
                    pass
            if agents_running or self._outside or not self.alive():
                self._idle_since = None
                return
            if self._idle_since is None:
                self._idle_since = self._now()
            elif self._now() - self._idle_since >= IDLE_S:
                self._stop()

    def stop(self) -> None:
        with self._lock:
            self._stop()

    def _stop(self) -> None:
        process, self._process, self._idle_since = self._process, None, None
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)

    def _started(self) -> dict[str, str]:
        self._stop()
        self._failed_at = self._now()  # until it is known to run
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            self.folder.chmod(0o700)
            (self.folder / "env").unlink(missing_ok=True)
            config = self.folder / "config"
            config.write_text(CONFIG)
            self._process = self._start(self.folder, config)
        except OSError:
            raise DeskError("no_screen", "The agents' screen could not start: is sway installed?") from None
        end = time.monotonic() + self._wait
        while time.monotonic() < end and self.alive():
            try:
                text = (self.folder / "env").read_text()
            except FileNotFoundError:
                time.sleep(0.05)
                continue
            told = self._checked(text)
            if told is None:
                break
            threading.Thread(target=self._watch, args=(self._process,), daemon=True).start()
            self._failed_at = None
            return told
        self._stop()
        raise DeskError("no_screen", "The agents' screen did not start properly.")

    def _watch(self, process: subprocess.Popen) -> None:
        """The desk is not looked at while ABEL's window is closed: this is what stops the screen then."""
        while True:
            time.sleep(self._every)
            if process is not self._process:
                return
            if self.tick is not None:
                try:
                    self.tick()
                except Exception:  # noqa: BLE001  (tmux gone, say: the next tick tries again)
                    pass

    def _checked(self, text: str) -> dict[str, str] | None:
        values = dict(line.split("=", 1) for line in text.splitlines() if "=" in line)
        wayland, display, sway = (values.get(name) for name in NAMES)
        if wayland is None or display is None or sway is None:
            return None
        if wayland.startswith("/") and Path(wayland).parent == self.folder:
            wayland = Path(wayland).name
        if not (_WAYLAND.fullmatch(wayland) and _DISPLAY.fullmatch(display) and _SWAYSOCK.fullmatch(Path(sway).name) and Path(sway).parent == self.folder):
            return None
        return {"WAYLAND_DISPLAY": str(self.folder / wayland), "DISPLAY": display, "SWAYSOCK": sway}
