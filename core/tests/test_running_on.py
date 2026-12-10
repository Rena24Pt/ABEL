"""She knows what she is running on: read from the backend for every request, never guessed."""

from __future__ import annotations

from pathlib import Path

import pytest

from abel_core.ipc import IpcServer
from abel_core.models import ModelInfo

from fakes import FakeLLM, text
from test_remote_brains import home, make, policy  # noqa: F401


class Models:
    def __init__(self, found=None, fail=False) -> None:
        self.found, self.fail, self.asked = found or [], fail, 0

    def list(self):
        self.asked += 1
        if self.fail:
            raise RuntimeError("down")
        return self.found


@pytest.fixture
def server(tmp_path: Path, policy):  # noqa: F811
    s, agent, made, recorder = make(tmp_path, policy)
    return IpcServer(agent, tmp_path / "abel.sock"), s, agent


def test_the_local_model_is_the_one_the_server_has_in_memory(server) -> None:
    ipc, s, agent = server
    agent.models = Models([ModelInfo("big-model-q4", "Big", "unloaded"), ModelInfo("inkling-2-mini-ud-q4_k_xl", "Inkling", "loaded", current=True)])
    running = ipc.running_on()
    assert running == {"model": "inkling-2-mini-ud-q4_k_xl", "backend": "the local model server at 127.0.0.1:8080", "mode": "local", "brain": "main"}
    about = ipc._about()
    assert "inkling-2-mini-ud-q4_k_xl" in about and "mode: local" in about and "read from the backend" in about
    ipc._about()
    assert agent.models.asked == 3  # asked again every time: never remembered


def test_a_model_that_is_not_known_is_said_to_be_unknown_not_invented(server) -> None:
    ipc, s, agent = server
    agent.models = Models(fail=True)
    assert ipc.running_on()["model"].startswith("unknown")
    agent.models = Models([ModelInfo("big-model-q4", "Big", "unloaded")])
    assert ipc.running_on()["model"].startswith("none loaded")
    agent.models = None
    assert ipc.running_on()["model"].startswith("unknown")


def test_a_cloud_brain_is_named_by_its_own_answers(server) -> None:
    ipc, s, agent = server
    s.switch(agent, "tunnel")
    first = ipc.running_on()
    assert first["mode"] == "cloud" and first["backend"] == "a cloud service at models.example.org" and "not named" in first["model"]
    import dataclasses

    agent.llm = FakeLLM(dataclasses.replace(text("hello"), model="provider-model-2026-10"))
    agent.handle("hi")
    assert ipc.running_on()["model"] == "provider-model-2026-10"
    s.switch(agent, "main")
    assert agent.model_reported is None  # the next backend speaks for itself


def test_resting_is_part_of_the_mode(server) -> None:
    ipc, s, agent = server
    agent.models = Models([ModelInfo("m", "M", "loaded")])
    agent.rest.active = True
    assert ipc.running_on()["mode"] == "local, resting for a game"
