import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from conftest import wait_for

from abel_core import cli
from abel_core.desk_store import DeskError
from abel_core.agents_screen import Screen, hyprland_paths

TOP = Path(__file__).resolve().parents[2]


def fake_sway(env_text, calls=None, write=True):
    """A stand-in for sway: writes the env file as sway's configuration would, then waits to be stopped."""

    def start(folder, config):
        assert config.read_text().startswith("output HEADLESS-1")
        if calls is not None:
            calls.append(folder)
        script = textwrap.dedent(f"""
            import pathlib, time
            folder = pathlib.Path({str(folder)!r})
            if {write!r}:
                (folder / "env.tmp").write_text({env_text.format(folder=folder)!r})
                (folder / "env.tmp").rename(folder / "env")
            time.sleep(60)
        """)
        return subprocess.Popen([sys.executable, "-c", script])

    return start


GOOD = "WAYLAND_DISPLAY=wayland-1\nDISPLAY=:5\nSWAYSOCK={folder}/sway-ipc.1000.42.sock\n"


@pytest.fixture
def screens():
    made = []

    def make(folder, start, **more):
        made.append(Screen(folder, start=start, wait=3.0, **more))
        return made[-1]

    yield make
    for screen in made:
        screen.stop()


def test_the_screen_starts_once_and_says_how_to_reach_it(tmp_path, screens):
    calls = []
    folder = tmp_path / "abel-agents"
    screen = screens(folder, fake_sway(GOOD, calls))
    told = screen.need()
    assert told == {"WAYLAND_DISPLAY": str(folder / "wayland-1"), "DISPLAY": ":5", "SWAYSOCK": str(folder / "sway-ipc.1000.42.sock")}
    assert screen.need() == told and len(calls) == 1 and screen.alive()
    assert folder.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("text", ["WAYLAND_DISPLAY=wayland-1\nDISPLAY=:0; rm\nSWAYSOCK={folder}/sway-ipc.1000.42.sock\n",
                                  "WAYLAND_DISPLAY=wayland-1\nDISPLAY=:5\nSWAYSOCK=/tmp/sway-ipc.1000.42.sock\n",
                                  "WAYLAND_DISPLAY=../wayland-1\nDISPLAY=:5\nSWAYSOCK={folder}/sway-ipc.1000.42.sock\n",
                                  "WAYLAND_DISPLAY=/elsewhere/wayland-1\nDISPLAY=:5\nSWAYSOCK={folder}/sway-ipc.1000.42.sock\n",
                                  "DISPLAY=:5\nSWAYSOCK={folder}/sway-ipc.1000.42.sock\n"])  # fmt: skip
def test_a_bad_env_file_is_refused(tmp_path, screens, text):
    screen = screens(tmp_path / "abel-agents", fake_sway(text))
    with pytest.raises(DeskError) as raised:
        screen.need()
    assert raised.value.code == "no_screen" and not screen.alive()


def test_a_screen_that_never_says_where_it_is_is_given_up(tmp_path, screens):
    screen = Screen(tmp_path / "abel-agents", start=fake_sway(GOOD, write=False), wait=0.5)
    with pytest.raises(DeskError):
        screen.need()
    assert not screen.alive()


def test_it_stops_a_minute_after_the_last_agent(tmp_path, screens):
    clock = [0.0]
    screen = screens(tmp_path / "abel-agents", fake_sway(GOOD), now=lambda: clock[0])
    screen.need()
    screen.settle(True)
    screen.settle(False)
    clock[0] = 59.0
    screen.settle(False)
    assert screen.alive()
    clock[0] = 60.0
    screen.settle(False)
    assert not screen.alive()


def test_an_outside_agent_keeps_it_on(tmp_path, screens):
    clock = [0.0]
    screen = screens(tmp_path / "abel-agents", fake_sway(GOOD), now=lambda: clock[0])
    screen.need(f"pid:{os.getpid()}")
    screen.settle(False)
    clock[0] = 120.0
    screen.settle(False)
    assert screen.alive()


def test_a_dead_screen_starts_again(tmp_path, screens):
    calls = []
    screen = screens(tmp_path / "abel-agents", fake_sway(GOOD, calls))
    screen.need()
    screen._process.kill()
    screen._process.wait()
    assert not screen.alive() and screen.need()["DISPLAY"] == ":5" and len(calls) == 2


def test_without_xwayland_agents_get_no_display_at_all(tmp_path, screens):
    screen = screens(tmp_path / "abel-agents", fake_sway("WAYLAND_DISPLAY=wayland-1\nDISPLAY=\nSWAYSOCK={folder}/sway-ipc.1000.42.sock\n"))
    told = screen.for_agents()
    assert told["DISPLAY"] == "" and told["HYPRLAND_INSTANCE_SIGNATURE"] == "" and told["WAYLAND_DISPLAY"].endswith("/wayland-1")


def test_when_the_screen_cannot_start_agents_get_no_screen_at_all(tmp_path):
    def missing(folder, config):
        raise FileNotFoundError("sway")

    told = Screen(tmp_path / "abel-agents", start=missing).for_agents()
    assert told == {"WAYLAND_DISPLAY": "", "DISPLAY": "", "SWAYSOCK": "", "HYPRLAND_INSTANCE_SIGNATURE": ""}


def test_hyprlands_sockets_are_found_to_be_hidden(tmp_path):
    (tmp_path / "hypr").mkdir()
    (tmp_path / "wayland-1").touch()
    found = hyprland_paths({"XDG_RUNTIME_DIR": str(tmp_path), "WAYLAND_DISPLAY": "wayland-1"})
    assert found == [tmp_path / "hypr", tmp_path / "wayland-1"]
    assert hyprland_paths({"XDG_RUNTIME_DIR": str(tmp_path), "WAYLAND_DISPLAY": "../x"}) == [tmp_path / "hypr"]
    assert hyprland_paths({"WAYLAND_DISPLAY": "wayland-1"}) == []


# --- abel screen ------------------------------------------------------------------------------------


@pytest.fixture
def core(tmp_path, monkeypatch):
    """A notice socket that answers ``abel screen`` with what the test puts in ``reply``."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    state = {"reply": None, "got": []}
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(tmp_path / "abel-notify.sock"))
    server.listen()

    def serve():
        while True:
            try:
                client, _ = server.accept()
            except OSError:
                return
            with client:
                state["got"].append(json.loads(client.makefile().readline()))
                client.sendall(json.dumps(state["reply"]).encode() + b"\n")

    threading.Thread(target=serve, daemon=True).start()
    yield state
    server.close()


def test_abel_screen_prints_only_exports(core, capsys, monkeypatch):
    monkeypatch.setenv("ABEL_AGENT", "pid:4242")
    core["reply"] = {"type": "agents_screen", "env": {"WAYLAND_DISPLAY": "/run/it's/wayland-1", "DISPLAY": ":1", "SWAYSOCK": "/run/s.sock",
                                                      "LD_PRELOAD": "/x.so", "EVIL": "$(rm)"}}  # fmt: skip
    assert cli.main(["screen"]) == 0
    assert capsys.readouterr().out.splitlines() == ["export WAYLAND_DISPLAY='/run/it'\"'\"'s/wayland-1'", "export DISPLAY=:1",
                                                    "export SWAYSOCK=/run/s.sock", "export HYPRLAND_INSTANCE_SIGNATURE=''"]  # fmt: skip
    assert core["got"] == [{"type": "agents_screen", "agent": "pid:4242"}]


@pytest.mark.parametrize("env", [{"WAYLAND_DISPLAY": "relative", "DISPLAY": ":1", "SWAYSOCK": "/s"},
                                 {"WAYLAND_DISPLAY": "/w\nexport X=1", "DISPLAY": ":1", "SWAYSOCK": "/s"},
                                 {"WAYLAND_DISPLAY": "/w", "DISPLAY": ":1; rm", "SWAYSOCK": "/s"}, {"WAYLAND_DISPLAY": "/w"}])  # fmt: skip
def test_abel_screen_prints_nothing_for_an_odd_answer(core, capsys, env):
    core["reply"] = {"type": "agents_screen", "env": env}
    assert cli.main(["screen"]) == 1 and capsys.readouterr().out == ""


def test_abel_screen_without_abel_prints_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert cli.main(["screen"]) == 1 and capsys.readouterr().out == ""


def test_the_shell_function_gives_the_agent_its_screen(tmp_path):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "abel").write_text('#!/bin/sh\necho "$@"\nexit 1\n')
    (bin_ / "claude").write_text('#!/bin/sh\necho "$ABEL_AGENT $$ $WAYLAND_DISPLAY $*"\n')
    for one in bin_.iterdir():
        one.chmod(0o755)
    done = subprocess.run(["bash", "-c", f"source {TOP}/contrib/shell/abel-agents.sh; claude --x"], capture_output=True, text=True,
                          env={"PATH": f"{bin_}:/usr/bin:/bin"}, timeout=30)  # fmt: skip
    assert done.stdout.strip() == "agent claude --x" and done.returncode == 1


def test_while_it_runs_the_desk_is_asked_to_look(tmp_path, screens):
    screen = screens(tmp_path / "abel-agents", fake_sway(GOOD), every=0.05)
    looked = []
    screen.tick = lambda: looked.append(True)
    screen.need()
    assert wait_for(lambda: looked)
    screen.stop()
    count = len(looked)
    time.sleep(0.2)
    assert len(looked) <= count + 1


def test_a_folder_that_cannot_be_made_gives_no_screen_never_mine(tmp_path, screens):
    (tmp_path / "abel-agents").write_text("a file where the folder should be")
    screen = screens(tmp_path / "abel-agents", fake_sway(GOOD))
    with pytest.raises(DeskError):
        screen.need()
    assert screen.for_agents()["WAYLAND_DISPLAY"] == ""


def test_running_agents_get_their_screen_back_after_a_restart(tmp_path, screens):
    calls = []
    screen = screens(tmp_path / "abel-agents", fake_sway(GOOD, calls))  # a new core: agents still run, no screen
    screen.settle(True)
    assert screen.alive() and len(calls) == 1 and screen.display() == str(tmp_path / "abel-agents" / "wayland-1")


def test_a_screen_that_will_not_start_is_not_tried_at_every_look(tmp_path):
    calls = []

    def missing(folder, config):
        calls.append(folder)
        raise FileNotFoundError("sway")

    clock = [0.0]
    screen = Screen(tmp_path / "abel-agents", start=missing, now=lambda: clock[0])
    screen.settle(True)
    screen.settle(True)
    clock[0] = 61.0
    screen.settle(True)
    assert len(calls) == 2


def test_after_a_failed_start_agents_do_not_wait_for_another_try(tmp_path):
    calls = []

    def missing(folder, config):
        calls.append(folder)
        raise FileNotFoundError("sway")

    clock = [0.0]
    screen = Screen(tmp_path / "abel-agents", start=missing, now=lambda: clock[0])
    for _ in range(3):
        assert screen.for_agents()["WAYLAND_DISPLAY"] == ""
    assert len(calls) == 1
    clock[0] = 61.0
    screen.for_agents()
    assert len(calls) == 2


def test_sways_complaints_go_to_the_cores_log(monkeypatch, tmp_path):
    import abel_core.agents_screen as agents_screen

    seen = {}
    monkeypatch.setattr(agents_screen.shutil, "which", lambda name: "/usr/bin/sway")
    monkeypatch.setattr(agents_screen.subprocess, "Popen", lambda argv, **kw: seen.update(kw))
    agents_screen._start_sway(tmp_path, tmp_path / "config")
    assert seen["stderr"] is None and seen["stdout"] == agents_screen.subprocess.DEVNULL


def test_outside_only_recovers_after_death(tmp_path, screens):
    calls = []
    screen = screens(tmp_path / "abel-agents", fake_sway(GOOD, calls))
    screen.need(f"pid:{os.getpid()}")
    screen._process.kill()
    screen._process.wait(timeout=2)
    screen.settle(False)
    assert screen.alive() and len(calls) == 2


def recording_sway(creators):
    start = fake_sway(GOOD)

    def observe(folder, config):
        creators.append(threading.current_thread())
        return start(folder, config)

    return observe


def test_concurrent_requests_and_settle_share_one_live_creator(tmp_path, screens):
    creators = []
    screen = screens(tmp_path / "agents", recording_sway(creators))
    barrier = threading.Barrier(8, timeout=5)

    def request(index):
        barrier.wait()
        if index % 2:
            screen.settle(True)
        return screen.need()

    with ThreadPoolExecutor(max_workers=8) as clients:
        replies = list(clients.map(request, range(8)))
    assert all(reply == replies[0] for reply in replies)
    assert len(creators) == 1 and creators[0].is_alive()
    process = screen._process
    screen.stop()
    assert process.returncode is not None and not creators[0].is_alive()
    screen.settle(True)
    with pytest.raises(DeskError, match="shutting down"):
        screen.need()
    assert len(creators) == 1 and screen.display() is screen.socket() is None


def test_idle_releases_the_creator_and_allows_a_fresh_launch(tmp_path, screens):
    clock = [0.0]
    creators = []
    screen = screens(tmp_path / "agents", recording_sway(creators), now=lambda: clock[0])
    screen.need()
    first = screen._process
    screen.settle(False)
    clock[0] = 60.0
    screen.settle(False)
    assert first.returncode is not None and not creators[0].is_alive()
    screen.need()
    assert screen.alive() and len(creators) == 2 and creators[1].is_alive()


def test_rapid_post_ready_crashes_share_one_retry_limit(tmp_path, screens, caplog):
    clock, calls = [0.0], []
    screen = screens(tmp_path / "agents", fake_sway(GOOD, calls), now=lambda: clock[0])
    for _ in range(2):
        screen.need()
        screen._process.kill()
        screen._process.wait(timeout=3)
    assert "exited with status" in caplog.text
    for now in (0.0, 15.0, 59.9):
        clock[0] = now
        screen.settle(True)
        assert screen.for_agents()["WAYLAND_DISPLAY"] == ""
        assert not screen.alive() and len(calls) == 2
    clock[0] = 60.0
    screen.settle(True)
    assert screen.alive() and len(calls) == 3


def test_watch_recovers_after_a_failed_restart_with_the_window_closed(tmp_path, screens, caplog):
    clock, attempts = [0.0], []
    start = fake_sway(GOOD)

    def fail_once(folder, config):
        attempts.append(folder)
        if len(attempts) == 2:
            return subprocess.Popen([sys.executable, "-c", "raise SystemExit(17)"])
        return start(folder, config)

    screen = screens(tmp_path / "agents", fail_once, now=lambda: clock[0], every=0.02)
    screen.tick = lambda: screen.settle(True)
    screen.need()
    first = screen._process
    first.kill()
    first.wait(timeout=3)
    wait_for(lambda: "exit status 17" in caplog.text)
    assert screen.display() is None and len(attempts) == 2
    clock[0] = 60.0
    wait_for(screen.display)
    assert screen.alive() and len(attempts) == 3


def test_stop_during_a_desk_tick_cannot_resurrect_sway(tmp_path, screens):
    calls = []
    screen = screens(tmp_path / "agents", fake_sway(GOOD, calls), every=0.02)
    started, release, done = threading.Event(), threading.Event(), threading.Event()

    def tick():
        started.set()
        release.wait(5)
        screen.settle(True)
        done.set()

    screen.tick = tick
    screen.need()
    assert started.wait(3)
    screen.stop()
    release.set()
    assert done.wait(3)
    assert len(calls) == 1 and not screen.alive()
