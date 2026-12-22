"""Test-wide safety net: no test may touch the real home folder's Abel files."""

from __future__ import annotations

import pytest


@pytest.fixture
def btrfs_identity(monkeypatch):
    """Keep actual directory pins and inode changes on non-Btrfs test hosts."""
    import os
    from abel_core import git_identity

    fields = dict(filesystem="btrfs", fs_uuid="12" * 16, subvol_uuid="34" * 16,
                  tree_id=257, birth_ns=1_700_000_000_000_000_001)
    monkeypatch.setattr(git_identity, "_probe", lambda fd: dict(inode=os.fstat(fd).st_ino, **fields))
    return fields


@pytest.fixture(autouse=True)
def isolated_xdg_dirs(tmp_path_factory, monkeypatch):
    """Point the audit log and the policy file at a temporary folder for every test."""
    base = tmp_path_factory.mktemp("xdg")
    # Worktree status reads trusted global ignores. Never inherit real Git settings.
    config = base / "gitconfig"
    config.touch(exist_ok=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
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


def wait_for(what, seconds: float = 5.0):
    """Look until ``what()`` is true, and give what it gave."""
    import time

    end = time.monotonic() + seconds
    while not (found := what()):
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.02)
    return found


@pytest.fixture
def tmux(tmp_path):
    """ABEL's tmux on a private socket, started as a child of the test and never as the real unit."""
    import shutil
    import subprocess

    from abel_core.tmux import Tmux, plain_env

    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    servers: list[subprocess.Popen] = []
    made = Tmux(tmp_path / "run" / "tmux.sock", launch=lambda argv: servers.append(subprocess.Popen(argv, stdin=subprocess.DEVNULL, env=plain_env())))
    yield made
    if servers:
        subprocess.run(made.argv("kill-server"), capture_output=True, timeout=5)
    for server in servers:
        server.wait(5)
