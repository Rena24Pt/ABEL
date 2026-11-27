"""Test-wide safety net: no test may touch the real home folder's Kiri files."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def isolated_xdg_dirs(tmp_path_factory, monkeypatch):
    """Point the audit log and the policy file at a temporary folder for every test."""
    base = tmp_path_factory.mktemp("xdg")
    monkeypatch.setenv("XDG_STATE_HOME", str(base / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(base / "config"))
