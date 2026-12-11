"""Test-wide safety net: no test may touch the real home folder's Abel files."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_xdg_dirs(tmp_path_factory, monkeypatch):
    """Point the audit log and the policy file at a temporary folder for every test."""
    base = tmp_path_factory.mktemp("xdg")
    monkeypatch.setenv("XDG_STATE_HOME", str(base / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(base / "config"))


@pytest.fixture(autouse=True)
def no_real_sealing(monkeypatch):
    """Tests never seal with the real machine secret (the TPM): unless a test asks for a sealer of
    its own, keys behave as on a machine that cannot seal."""
    from abel_core import keys

    monkeypatch.setattr(keys, "sealer", lambda: None)


@pytest.fixture(autouse=True)
def no_real_voice_service(monkeypatch):
    """No test asks systemd which process the voice service is: a machine where it runs would give
    other answers than one where it does not. A test that needs one sets ``server.voice_pid``."""
    from abel_core import ipc

    monkeypatch.setattr(ipc, "voice_service_pid", lambda: None)
