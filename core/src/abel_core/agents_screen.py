"""The agents' screen: a sway with no monitor, where the windows that coding agents open appear instead of on the owner's.

The core starts it when an agent needs it and stops it a minute after the last agent has ended. Agents reach it through
a single Wayland socket in the guest. The private compositor folder holds its sockets and an ``env``
file that sway's configuration writes once it runs, so that the core learns the names it picked.
"""

import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from abel_core import markers
from abel_core.desk_store import DeskError

LOG = logging.getLogger(__name__)
NAMES = ("WAYLAND_DISPLAY", "DISPLAY", "SWAYSOCK")
IDLE_S = 60.0  # it stops this long after the last agent ended
RETRY_S = 60.0
_WAYLAND = re.compile(r"wayland-[0-9]{1,3}")
_SWAYSOCK = re.compile(r"sway-ipc\.[0-9]{1,10}\.[0-9]{1,10}\.sock")
_DISPLAY = re.compile(r"(:[0-9]{1,3})?")

# Fixed geometry for the private viewer. Only Wayland applications are supported.
CONFIG = """output HEADLESS-1 resolution 1280x720
swaybg_command -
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
        self._retry_after = 0.0
        # Linux ties Bubblewrap's parent-death signal to the thread that calls
        # Popen. Keep that worker alive across IPC disconnects and desk ticks.
        self._owner: ThreadPoolExecutor | None = None
        self._watch_stop: threading.Event | None = None
        self._closed = False
        self._lock = threading.Lock()

    def alive(self) -> bool:
        process = self._process
        return process is not None and process.poll() is None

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
            if self._closed:
                raise DeskError("no_screen", "The private screen is shutting down.")
            if markers.valid(agent) and agent.startswith("pid:"):
                self._outside.add(int(agent[4:]))
            self._idle_since = None
            self._ensure()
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
            if self._closed:
                return
            self._outside = {pid for pid in self._outside if Path(f"/proc/{pid}").exists()}
            if agents_running or self._outside:
                self._idle_since = None
                try:
                    self._ensure()
                except DeskError:
                    pass  # The next desk tick will retry after the cooldown.
                return
            if not self.alive():
                self._stop()
            elif self._idle_since is None:
                self._idle_since = self._now()
            elif self._now() - self._idle_since >= IDLE_S:
                self._stop()

    def stop(self) -> None:
        """Final shutdown. An in-flight desk tick or request must not restart Sway."""
        with self._lock:
            self._closed = True
            self._stop()

    def _stop(self) -> None:
        if self._watch_stop is not None:
            self._watch_stop.set()
            self._watch_stop = None
        try:
            self._stop_process()
        finally:
            if self._owner is not None:
                self._owner.shutdown()
                self._owner = None

    def _stop_process(self) -> None:
        process, self._process, self._idle_since = self._process, None, None
        self._told = {}
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)

    def _ensure(self) -> None:
        """Called under the screen lock. Only the spawn itself runs on the owner."""
        if self.alive():
            return
        if self.tick is not None and self._watch_stop is None:
            stop = threading.Event()
            threading.Thread(target=self._watch, args=(stop,), daemon=True).start()
            self._watch_stop = stop
        if self._now() < self._retry_after:
            raise DeskError("no_screen", "The private screen failed recently. Retry in a minute and check the core log.")
        previous = self._process
        if previous is not None:
            LOG.warning("Private Sway exited with status %s. Restarting.", previous.returncode)
        self._stop_process()
        try:
            self._told = self._started()
        except (OSError, UnicodeError, DeskError) as exc:
            self._stop_process()
            self._retry_after = self._now() + RETRY_S
            reason = str(exc) if isinstance(exc, DeskError) else type(exc).__name__
            LOG.warning("Private Sway startup failed (%s). Retrying is limited to once a minute.", reason)
            raise DeskError("no_screen", f"Private screen unavailable ({reason}). Check Sway, Bubblewrap and the core log.") from None
        # Allow one immediate recovery, even when Sway died just after
        # announcing readiness. Repeated short-lived successes must back off.
        if previous is not None:
            self._retry_after = self._now() + RETRY_S

    def _started(self) -> dict[str, str]:
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.folder.chmod(0o700)
        (self.folder / "env").unlink(missing_ok=True)
        config = self.folder / "config"
        config.write_text(CONFIG)
        if self._owner is None:
            self._owner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="abel-sway")
        self._process = self._owner.submit(self._start, self.folder, config).result()
        end = time.monotonic() + self._wait
        while time.monotonic() < end:
            if not self.alive():
                raise DeskError("no_screen", f"exit status {self._process.returncode} before readiness")
            try:
                text = (self.folder / "env").read_text()
            except FileNotFoundError:
                time.sleep(0.05)
                continue
            told = self._checked(text)
            if told is None:
                raise DeskError("no_screen", "invalid private display settings")
            return told
        raise DeskError("no_screen", "readiness timed out")

    def _watch(self, stop: threading.Event) -> None:
        """Keep checking demand through a failed recovery, even with the window closed."""
        while not stop.wait(self._every):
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
