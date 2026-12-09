"""Rest mode: while the user plays a game, ABEL gives the GPU back and rests.

A game is taken to be running when a window is fullscreen on a monitor **and** the GPU is busy,
for a short while (two looks, ten seconds apart). Then the local model is unloaded (its video
memory is what a game needs) and stays unloaded: a question asked meanwhile is offered to the
cloud brain, with the usual confirmation, instead of loading the model again. When no window is
fullscreen any more for half a minute, she is back; the model returns with the next question.

The user has the last word: ``/rest on`` rests until ``/rest off``; ``/rest off`` wakes her, and
if that was a false alarm (a film, a fullscreen editor) she does not rest again until that
fullscreen window is gone.

Everything here only *reads* the system (``hyprctl`` for windows, ``nvidia-smi`` for the GPU),
with fixed argument lists and time limits. The rules are a small state machine without I/O
(``RestMode``); looking at the system is separate (``look``), so the rules are tested alone.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable

SAFE_PATH = "/usr/bin:/bin"
LOOK_EVERY_S = 10.0
GPU_BUSY_PERCENT = 50  # a film in fullscreen stays well under this; a game does not
LOOKS_TO_REST = 2  # busy fullscreen looks in a row before she rests (20 s)
LOOKS_TO_WAKE = 3  # looks in a row without a fullscreen window before she is back (30 s)
GAME_STARTS_WITHIN_S = 180.0  # after she started a game herself: how long it may take to appear
_PROBE_TIMEOUT_S = 3.0


class RestMode:
    """Whether she is resting, and why. ``on_change(active)`` is called on every change."""

    def __init__(self, on_change: Callable[[bool], None] | None = None) -> None:
        self.on_change = on_change
        self.active = False
        self.forced = False  # resting because the user said so, until they say otherwise
        self._busy = 0
        self._calm = 0
        self._not_a_game = False  # the user woke her during this fullscreen window: leave it be
        self._fullscreen = False  # what the last look saw
        self._expecting_until = 0.0  # she started a game herself: until then, no window is no reason to wake
        self._lock = threading.Lock()

    def game_started(self, now: float | None = None) -> None:
        """She herself just started a game for the user: she rests at once, without waiting to see it
        (a game takes a minute to open, and its memory is needed before that). If no fullscreen
        window ever comes, she is back when the wait is over, as after any game."""
        with self._lock:
            self._expecting_until = (time.monotonic() if now is None else now) + GAME_STARTS_WITHIN_S
            self._not_a_game = False
            changed = not self.active
            self.active = True
            self._busy = self._calm = 0
        if changed:
            self._tell(True)

    def look(self, fullscreen: bool, gpu_percent: int | None, now: float | None = None) -> None:
        """One look at the desktop: is a window fullscreen, and how busy is the GPU (None: unknown)?"""
        with self._lock:
            expecting = (time.monotonic() if now is None else now) < self._expecting_until
            self._fullscreen = fullscreen
            if not fullscreen:
                self._not_a_game = False
            if self.forced:
                return
            playing = fullscreen and gpu_percent is not None and gpu_percent >= GPU_BUSY_PERCENT
            if not self.active:
                self._busy = self._busy + 1 if playing else 0
                change = self._busy >= LOOKS_TO_REST and not self._not_a_game
            else:
                self._calm = self._calm + 1 if not fullscreen and not expecting else 0
                change = self._calm >= LOOKS_TO_WAKE
            if not change:
                return
            self.active = not self.active
            self._busy = self._calm = 0
            active = self.active
        self._tell(active)

    def rest(self) -> None:
        """The user: rest now, until told otherwise."""
        with self._lock:
            changed = not self.active
            self.active = self.forced = True
        if changed:
            self._tell(True)

    def wake(self) -> None:
        """The user: be awake. A fullscreen window that is open right now is not a game to her."""
        with self._lock:
            self._expecting_until = 0.0
            changed = self.active
            self.active = self.forced = False
            self._busy = self._calm = 0
            self._not_a_game = self._fullscreen  # only a window that is there can be "not a game"
        if changed:
            self._tell(False)

    def describe(self) -> str:
        if self.forced:
            return "Resting because you said so. /rest off wakes me."
        if self.active:
            return "Resting: a game seems to be running. /rest off wakes me (and I will leave this one alone)."
        if self._not_a_game:
            return "Awake. I will not rest for the window that is fullscreen now."
        return "Awake. I rest by myself when a game runs; /rest on rests now."

    def _tell(self, active: bool) -> None:
        if self.on_change is not None:
            try:
                self.on_change(active)
            except Exception:  # noqa: BLE001  (what follows from resting must never break the watching)
                pass


# --- looking at the system -------------------------------------------------------------------


def _run(argv: list[str]) -> str | None:
    env = {"PATH": SAFE_PATH, "LANG": "C.UTF-8"}
    env.update({k: os.environ[k] for k in ("XDG_RUNTIME_DIR", "HYPRLAND_INSTANCE_SIGNATURE") if k in os.environ})
    try:
        done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=_PROBE_TIMEOUT_S, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def fullscreen_from(clients_json: str | None, monitors_json: str | None) -> bool:
    """Is a window truly fullscreen (not merely maximised) on a workspace that is on screen?"""
    try:
        clients, monitors = json.loads(clients_json or ""), json.loads(monitors_json or "")
        shown = {m["activeWorkspace"]["id"] for m in monitors if isinstance(m, dict)}
        return any(
            isinstance(c, dict) and c.get("fullscreen") == 2 and c.get("mapped", True) and not c.get("hidden", False)
            and isinstance(c.get("workspace"), dict) and c["workspace"].get("id") in shown
            for c in clients
        )  # fmt: skip
    except (ValueError, TypeError, KeyError):
        return False


def gpu_from(text: str | None) -> int | None:
    """The busiest GPU's load in percent, from ``nvidia-smi``'s plain numbers. None when unknown."""
    values = []
    for line in (text or "").splitlines():
        word = line.strip()
        if word.isascii() and word.isdigit() and len(word) <= 3:
            values.append(int(word))
    return max(values) if values else None


def look() -> tuple[bool, int | None]:
    """(a window is fullscreen, GPU load in percent or None). The GPU is only asked when it matters."""
    hyprctl = shutil.which("hyprctl", path=SAFE_PATH)
    if not hyprctl:
        return False, None
    fullscreen = fullscreen_from(_run([hyprctl, "-j", "clients"]), _run([hyprctl, "-j", "monitors"]))
    if not fullscreen:
        return False, None
    smi = shutil.which("nvidia-smi", path=SAFE_PATH)
    return True, gpu_from(_run([smi, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"])) if smi else None


def watch(mode: RestMode, stop: threading.Event, *, every_s: float = LOOK_EVERY_S, looker: Callable[[], tuple[bool, int | None]] = look) -> None:
    """Look at the desktop every few seconds until ``stop`` is set (run in a thread of its own)."""
    while not stop.wait(every_s):
        try:
            mode.look(*looker())
        except Exception:  # noqa: BLE001  (a failed look is just no look)
            continue
