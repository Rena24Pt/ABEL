"""Tests for rest mode (phase 7): the rules, reading the desktop, and what the core does while resting."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from abel_core import rest
from abel_core.rest import LOOKS_TO_REST, LOOKS_TO_WAKE, RestMode, fullscreen_from, gpu_from


def mode() -> tuple[RestMode, list[bool]]:
    changes: list[bool] = []
    return RestMode(changes.append), changes


# --- the rules -----------------------------------------------------------------------------


def test_a_fullscreen_window_with_a_busy_gpu_for_a_while_means_rest() -> None:
    m, changes = mode()
    for _ in range(LOOKS_TO_REST - 1):
        m.look(True, 90)
    assert not m.active and changes == []  # not yet: one busy moment is not a game
    m.look(True, 90)
    assert m.active and changes == [True]
    m.look(True, 95)
    assert changes == [True]  # told once


@pytest.mark.parametrize("looks", [
    [(True, 10), (True, 20), (True, 49)],          # a film: fullscreen, GPU calm
    [(False, 99), (False, 99), (False, 99)],       # heavy GPU work in a window (a render, the model itself)
    [(True, None), (True, None), (True, None)],    # GPU load unknown: no guessing
    [(True, 90), (False, 90), (True, 90)],         # not in a row
    [(True, 90), (True, 30), (True, 90)],
])  # fmt: skip
def test_what_is_not_a_game_does_not_send_him_to_rest(looks) -> None:
    m, changes = mode()
    for look in looks:
        m.look(*look)
    assert not m.active and changes == []


def test_he_comes_back_when_nothing_is_fullscreen_for_a_while() -> None:
    m, changes = mode()
    m.look(True, 90), m.look(True, 90)
    m.look(True, 5)  # a loading screen: still fullscreen, GPU calm: still resting
    m.look(False, None), m.look(False, None)
    m.look(True, 2)  # tabbed back in
    for _ in range(LOOKS_TO_WAKE - 1):
        m.look(False, None)
    assert m.active and changes == [True]
    m.look(False, None)
    assert not m.active and changes == [True, False]


def test_the_user_can_send_him_to_rest_and_wake_him() -> None:
    m, changes = mode()
    m.rest()
    assert m.active and m.forced and changes == [True]
    for _ in range(10):
        m.look(False, None)  # nothing is running: she rests anyway, because she was told to
    assert m.active
    m.rest()
    assert changes == [True]
    m.wake()
    assert not m.active and not m.forced and changes == [True, False]
    m.wake()
    assert changes == [True, False]
    assert "Awake" in m.describe()


def test_woken_during_a_fullscreen_window_he_leaves_that_one_alone() -> None:
    m, changes = mode()
    m.look(True, 90), m.look(True, 90)
    m.wake()  # "it is not a game"
    for _ in range(10):
        m.look(True, 99)
    assert not m.active and changes == [True, False] and "will not rest" in m.describe()
    m.look(False, None)  # that window is gone
    m.look(True, 90), m.look(True, 90)  # a real game later
    assert m.active and changes == [True, False, True]


def test_woken_with_nothing_fullscreen_there_is_no_window_to_leave_alone() -> None:
    m, changes = mode()
    m.rest()
    m.wake()
    assert "rest by myself" in m.describe() and "will not rest" not in m.describe()
    m.look(True, 90), m.look(True, 90)
    assert m.active  # the next game still sends her to rest


def test_a_failing_listener_does_not_stop_the_rules() -> None:
    def broken(active: bool) -> None:
        raise RuntimeError("the avatar is gone")

    m = RestMode(broken)
    m.look(True, 90), m.look(True, 90)
    assert m.active
    m.wake()
    assert not m.active


def test_describe_says_why() -> None:
    m, _ = mode()
    assert "rest by myself" in m.describe()
    m.look(True, 90), m.look(True, 90)
    assert "game" in m.describe()
    m.rest()
    assert "because you said so" in m.describe()


# --- reading the desktop -----------------------------------------------------------------------


MONITORS = json.dumps([{"name": "A", "activeWorkspace": {"id": 1}}, {"name": "B", "activeWorkspace": {"id": 11}}])


def clients(*windows: dict) -> str:
    return json.dumps([{"mapped": True, "hidden": False, **w} for w in windows])


def test_only_a_truly_fullscreen_window_on_a_shown_workspace_counts() -> None:
    assert fullscreen_from(clients({"fullscreen": 2, "workspace": {"id": 11}}), MONITORS) is True
    assert fullscreen_from(clients({"fullscreen": 1, "workspace": {"id": 1}}), MONITORS) is False  # maximised
    assert fullscreen_from(clients({"fullscreen": 0, "workspace": {"id": 1}}), MONITORS) is False
    assert fullscreen_from(clients({"fullscreen": 2, "workspace": {"id": 5}}), MONITORS) is False  # not on screen
    assert fullscreen_from(clients({"fullscreen": 2, "workspace": {"id": 1}, "hidden": True}), MONITORS) is False
    assert fullscreen_from(clients({"fullscreen": True, "workspace": {"id": 1}}), MONITORS) is False  # not the number 2


@pytest.mark.parametrize(("a", "b"), [(None, None), ("", ""), ("not json", MONITORS), ("{}", MONITORS), ("[1, 2]", MONITORS),
                                      (clients({"fullscreen": 2, "workspace": 3}), MONITORS), (clients(), "[{}]"),
                                      (clients({"fullscreen": 2, "workspace": {"id": 1}}), "null")])  # fmt: skip
def test_unreadable_answers_mean_no_fullscreen(a, b) -> None:
    assert fullscreen_from(a, b) is False


def test_gpu_load_is_the_busiest_card_or_unknown() -> None:
    assert gpu_from("37\n") == 37
    assert gpu_from("5\n92\n") == 92
    for bad in [None, "", "N/A\n", "[Not Supported]", "12 %", "-5", "1e3", "９９", "9999"]:
        assert gpu_from(bad) is None, bad


def test_the_gpu_is_only_asked_when_a_window_is_fullscreen(monkeypatch, tmp_path: Path) -> None:
    asked: list[str] = []

    def fake_run(argv: list[str]) -> str:
        asked.append(Path(argv[0]).name)
        return {"clients": clients({"fullscreen": 0, "workspace": {"id": 1}}), "monitors": MONITORS}.get(argv[-1], "80\n")

    monkeypatch.setattr(rest, "_run", fake_run)
    monkeypatch.setattr(rest.shutil, "which", lambda name, path=None: f"/usr/bin/{name}")
    assert rest.look() == (False, None) and "nvidia-smi" not in asked
    monkeypatch.setattr(rest, "_run", lambda argv: {"clients": clients({"fullscreen": 2, "workspace": {"id": 1}}), "monitors": MONITORS}.get(argv[-1], "80\n"))
    assert rest.look() == (True, 80)
    monkeypatch.setattr(rest.shutil, "which", lambda name, path=None: None)
    assert rest.look() == (False, None)  # no Hyprland: she simply never rests by herself


def test_the_watcher_looks_until_stopped_and_survives_a_failed_look() -> None:
    m, changes = mode()
    stop = threading.Event()
    looks = iter([(True, 90), RuntimeError("hyprctl hung"), (True, 90), (True, 90)])

    def looker():
        try:
            value = next(looks)
        except StopIteration:
            stop.set()
            return False, None
        if isinstance(value, Exception):
            raise value
        return value

    rest.watch(m, stop, every_s=0.001, looker=looker)
    assert changes == [True]


# --- what the core does while resting ----------------------------------------------------------


from abel_core.agent import Agent, build_registry  # noqa: E402
from abel_core.audit import AuditLog  # noqa: E402
from abel_core.cloud import CloudConfig, CloudResult, CloudService  # noqa: E402
from abel_core.commands import run_text_command  # noqa: E402
from abel_core.ipc import IpcServer  # noqa: E402
from abel_core.permissions import Policy  # noqa: E402

from fakes import FakeLLM, text  # noqa: E402
from test_ipc import Client  # noqa: E402


class Models:
    def __init__(self) -> None:
        self.unloads = 0

    def list(self):
        return []

    def unload(self) -> None:
        self.unloads += 1


class Backend:
    name = "fake"
    modes = ("read_only",)

    def __init__(self) -> None:
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        return CloudResult("From the cloud: 42.", True, session_id="s1", cost_usd=0.01, duration_ms=5, turns=1, model="claude-x")


@pytest.fixture
def running(tmp_path: Path):
    servers: list[IpcServer] = []

    def start(*script, cloud: bool = False) -> tuple[IpcServer, Agent, FakeLLM, Models, Backend]:
        (tmp_path / "home").mkdir(exist_ok=True)
        (tmp_path / "etc").mkdir(exist_ok=True)
        policy = Policy.default(home=tmp_path / "home", etc=tmp_path / "etc")
        audit, llm, models, backend = AuditLog(tmp_path / "audit.jsonl"), FakeLLM(*script), Models(), Backend()
        service = CloudService(policy, CloudConfig(), backend, audit) if cloud else None
        agent = Agent(llm, build_registry(policy), audit, policy=policy, models=models, cloud=service)
        server = IpcServer(agent, tmp_path / f"abel-{len(servers)}.sock")
        server.start()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return server, agent, llm, models, backend

    yield start
    for server in servers:
        server.close()


def test_going_to_rest_unloads_the_model_and_tells_the_avatar(running, tmp_path: Path) -> None:
    server, agent, llm, models, _ = running()
    her = Client(server.path)
    assert her.until("hello")["state"] == "idle"
    agent.rest.look(True, 90), agent.rest.look(True, 90)
    assert her.until("state")["value"] == "resting"
    assert models.unloads == 1
    for _ in range(LOOKS_TO_WAKE):
        agent.rest.look(False, None)
    assert her.until("state")["value"] == "idle"
    assert models.unloads == 1 and llm.calls == []  # waking loads nothing by itself
    log = (tmp_path / "audit.jsonl").read_text()
    assert '"event":"rest","active":true' in log and '"model_unloaded":true' in log and '"active":false' in log
    her.close()


def test_a_model_that_is_not_loaded_is_not_unloaded_again(running) -> None:
    server, agent, llm, models, _ = running()
    llm.is_loaded = lambda: False
    agent.rest.rest()
    assert models.unloads == 0 and agent.rest.active


def test_an_avatar_that_connects_while_he_rests_is_told_so(running) -> None:
    server, agent, *_ = running()
    agent.rest.rest()
    her = Client(server.path)
    assert her.until("hello")["state"] == "resting"
    her.close()


def test_a_question_while_resting_never_reaches_the_local_model(running) -> None:
    server, agent, llm, models, _ = running(text("should never be said"))
    agent.rest.rest()
    her = Client(server.path)
    her.until("hello")
    her.send({"type": "user_message", "text": "What is on my disk?"})
    answer = her.until("assistant_message")
    assert "resting" in answer["text"] and "/rest off" in answer["text"]
    assert her.until("state")["value"] == "resting"
    assert llm.calls == []  # the model stays where it is: unloaded
    her.close()


def test_with_a_cloud_brain_the_question_is_offered_to_it_after_a_yes(running) -> None:
    server, agent, llm, models, backend = running(cloud=True)
    agent.rest.rest()
    her = Client(server.path)
    her.until("hello")
    her.send({"type": "user_message", "text": "Explain what a mutex is."})
    card = her.until("confirm_request")
    assert card["level"] == "cloud" and "Explain what a mutex is." in json.dumps(card["details"])
    assert backend.requests == []  # nothing left the machine before the yes
    her.send({"type": "confirm_response", "id": card["id"], "approved": True})
    answer = her.until("assistant_message")
    assert answer["text"] == "From the cloud: 42." and answer["source"] != "local"
    assert her.until("state")["value"] == "resting" and llm.calls == []
    her.close()


def test_a_no_to_the_cloud_keeps_it_here(running) -> None:
    server, agent, llm, models, backend = running(cloud=True)
    agent.rest.rest()
    her = Client(server.path)
    her.until("hello")
    her.send({"type": "user_message", "text": "Explain what a mutex is."})
    card = her.until("confirm_request")
    her.send({"type": "confirm_response", "id": card["id"], "approved": False})
    answer = her.until("assistant_message")
    assert "resting" in answer["text"] and backend.requests == [] and llm.calls == []
    her.close()


def test_awake_again_questions_go_to_the_local_model(running) -> None:
    server, agent, llm, *_ = running(text("Here I am."))
    agent.rest.rest()
    agent.rest.wake()
    her = Client(server.path)
    assert her.until("hello")["state"] == "idle"
    her.send({"type": "user_message", "text": "hello"})
    assert her.until("assistant_message")["text"] == "Here I am."
    her.close()


def test_the_rest_command(running) -> None:
    _, agent, _, models, _ = running()
    assert "Awake" in run_text_command(agent, "/rest")
    assert "because you said so" in run_text_command(agent, "/rest on") and agent.rest.active and models.unloads == 1
    assert "Awake" in run_text_command(agent, "/rest off") and not agent.rest.active
    for bad in ["/rest now", "/rest on off", "/rest ON"]:
        assert run_text_command(agent, bad).startswith("Usage:")
    assert not agent.rest.active


def test_a_game_he_started_himself_sends_him_to_rest_at_once_and_is_waited_for() -> None:
    m, changes = mode()
    m.game_started(now=1000.0)
    assert changes == [True] and m.active and not m.forced
    # The game takes a while to open: no fullscreen window yet is no reason to wake.
    for second in range(0, 170, 10):
        m.look(False, None, now=1000.0 + second)
    assert m.active and changes == [True]
    # It appeared: she stays resting while it is there, and wakes as usual when it is gone.
    m.look(True, 90, now=1100.0)
    for second in (1300.0, 1310.0, 1320.0):
        m.look(False, None, now=second)
    assert not m.active and changes == [True, False]


def test_a_game_that_never_appears_does_not_keep_him_resting() -> None:
    m, changes = mode()
    m.game_started(now=0.0)
    for second in (190.0, 200.0, 210.0):
        m.look(False, None, now=second)
    assert not m.active and changes == [True, False]


def test_waking_him_ends_the_wait_for_a_game() -> None:
    m, changes = mode()
    m.game_started(now=0.0)
    m.wake()
    m.look(True, 10, now=5.0)  # something fullscreen that is not busy: no rest
    assert not m.active and changes == [True, False]
