import shutil
import subprocess
from pathlib import Path

import pytest

TOP = Path(__file__).resolve().parents[2]


@pytest.mark.skipif(shutil.which("lua") is None, reason="lua is not installed")
def test_the_window_hook_finds_the_agent_and_only_a_living_one():
    done = subprocess.run(["lua", "contrib/hypr/test-abel-agents.lua"], cwd=TOP, capture_output=True, text=True, timeout=30)
    assert (done.returncode, done.stdout.strip()) == (0, "ok"), done.stderr
