"""Tests for top_apps: which running apps use the most memory, CPU and video memory (read-only)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from kiri_core.agent import Agent, build_registry
from kiri_core.audit import AuditLog
from kiri_core.permissions import Policy
from kiri_core.tools.system import TopApps

from fakes import FakeLLM, calls, text

PAGE = os.sysconf("SC_PAGE_SIZE")
TICKS = os.sysconf("SC_CLK_TCK")
MB = 1024 * 1024


def process(proc: Path, pid: int, comm: str, exe: str | None, *, rss_mb: int, pss_mb: int | None = None, ticks: int = 0,
            cmdline: list[str] | None = None) -> None:  # fmt: skip
    folder = proc / str(pid)
    folder.mkdir(parents=True, exist_ok=True)
    fields = ["S"] + ["0"] * 10 + [str(ticks), "0"] + ["0"] * 30
    (folder / "stat").write_text(f"{pid} ({comm}) " + " ".join(fields) + "\n")
    (folder / "statm").write_text(f"0 {rss_mb * MB // PAGE} 0 0 0 0 0\n")
    if pss_mb is not None:
        (folder / "smaps_rollup").write_text(f"Rss: {rss_mb * 1024} kB\nPss: {pss_mb * 1024} kB\n")
    if exe is not None:
        (folder / "exe").symlink_to(exe)
    (folder / "cmdline").write_bytes(b"\0".join(a.encode() for a in (cmdline or [exe or comm])) + b"\0")


@pytest.fixture
def proc(tmp_path: Path) -> Path:
    proc = tmp_path / "proc"
    # A browser: three processes with different names but one program. Shared memory counted once (PSS).
    process(proc, 100, "librewolf", "/usr/lib/librewolf/librewolf", rss_mb=900, pss_mb=600)
    process(proc, 101, "Isolated Web Co", "/usr/lib/librewolf/librewolf", rss_mb=700, pss_mb=300)
    process(proc, 102, "WebExtensions", "/usr/lib/librewolf/librewolf", rss_mb=400, pss_mb=100)
    process(proc, 200, "strata-poly", "/opt/polystrata/strata-poly", rss_mb=2000, pss_mb=1900)
    process(proc, 300, "python", "/usr/bin/python3.14", rss_mb=50, pss_mb=48,
            cmdline=["/srv/work/app/.venv/bin/python", "-m", "kiri_core", "--serve"])
    process(proc, 301, "python3", "/usr/bin/python3.14", rss_mb=30, pss_mb=30,
            cmdline=["python3", "/srv/work/scripts/backup job.py", "--token", "s3cr3t-value"])
    process(proc, 400, "systemd", None, rss_mb=12)  # another user's process: no exe, no PSS
    process(proc, 500, "game (x86)", "/games/Big Game/game.exe", rss_mb=300, pss_mb=300)
    (proc / "self").mkdir()
    (proc / "meminfo").write_text("MemTotal: 32000000 kB\nMemAvailable: 16000000 kB\n")
    (proc / "not-a-pid").mkdir()
    return proc


def tool(proc: Path, tmp_path: Path, busy: dict[int, int] | None = None, gpu: dict[int, int] | None = None) -> TopApps:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)

    def sleep(seconds: float) -> None:  # "time passes": the busy processes use CPU ticks meanwhile
        for pid, ticks in (busy or {}).items():
            stat = proc / str(pid) / "stat"
            fields = stat.read_text().rsplit(")", 1)
            rest = fields[1].split()
            rest[11] = str(int(rest[11]) + ticks)
            stat.write_text(fields[0] + ") " + " ".join(rest) + "\n")

    return TopApps(Policy.default(home=home, etc=tmp_path / "etc"), proc=proc, sample_s=1.0, sleep=sleep,
                   gpu_memory=lambda: {pid: mb * MB for pid, mb in (gpu or {}).items()})  # fmt: skip


def run(t: TopApps, **arguments) -> dict:
    return t.run(t.Params.model_validate(arguments)).data


def by_name(data: dict) -> dict[str, dict]:
    return {a["name"]: a for a in data["apps"]}


def test_processes_of_one_program_are_one_app_and_memory_is_not_counted_twice(proc, tmp_path) -> None:
    data = run(tool(proc, tmp_path))
    apps = by_name(data)
    assert apps["librewolf"]["processes"] == 3
    assert apps["librewolf"]["memory_bytes"] == 1000 * MB  # 600 + 300 + 100: each one's fair share
    assert [a["name"] for a in data["apps"]][:2] == ["strata-poly", "librewolf"]  # biggest first
    assert apps["strata-poly"]["memory"] == "2.0 GB"  # its fair share: 1900 MiB


def test_scripts_are_named_by_what_they_run_without_their_arguments(proc, tmp_path) -> None:
    data = run(tool(proc, tmp_path))
    names = set(by_name(data))
    assert "python (kiri_core)" in names and "python (backup job.py)" in names
    dumped = json.dumps(data)
    assert "s3cr3t" not in dumped and "--token" not in dumped and "/srv/work" not in dumped


def test_a_process_whose_program_cannot_be_seen_goes_by_its_short_name(proc, tmp_path) -> None:
    apps = by_name(run(tool(proc, tmp_path)))
    assert apps["systemd"]["memory_bytes"] == 12 * MB  # no fair-share figure for it: the plain one
    assert apps["game.exe"]["processes"] == 1


def test_cpu_is_measured_over_a_moment(proc, tmp_path) -> None:
    data = run(tool(proc, tmp_path, busy={500: TICKS * 2, 101: TICKS // 2}), by="cpu")
    apps = by_name(data)
    assert [a["name"] for a in data["apps"]][:2] == ["game.exe", "librewolf"]
    assert apps["game.exe"]["cpu_percent"] == 200.0 and apps["librewolf"]["cpu_percent"] == 50.0
    assert apps["strata-poly"]["cpu_percent"] == 0.0
    assert data["cpu_cores"] >= 1 and "one core" in data["note"]


def test_video_memory_is_reported_per_app(proc, tmp_path) -> None:
    data = run(tool(proc, tmp_path, gpu={200: 14000, 100: 150, 9999: 50}), by="gpu_memory")
    assert data["apps"][0]["name"] == "strata-poly" and data["apps"][0]["gpu_memory"] == "14.7 GB"
    assert by_name(data)["librewolf"]["gpu_memory_bytes"] == 150 * MB
    assert "gpu_memory" not in by_name(data)["systemd"]


def test_the_answer_names_the_top_of_each_kind(proc, tmp_path) -> None:
    data = run(tool(proc, tmp_path, busy={500: TICKS}, gpu={200: 14000}))
    assert data["biggest"] == {"memory": "strata-poly", "cpu": "game.exe", "gpu_memory": "strata-poly"}
    assert data["memory_total"] == "32.8 GB" and data["memory_available"] == "16.4 GB"


def test_the_list_is_limited_and_says_so(proc, tmp_path) -> None:
    for n in range(40):
        process(proc, 1000 + n, f"tool{n}", f"/usr/bin/tool{n}", rss_mb=n + 1, pss_mb=n + 1)
    data = run(tool(proc, tmp_path))
    assert len(data["apps"]) == 10 and data["truncated"] is True and data["processes"] == 48


def test_a_process_that_ends_meanwhile_is_just_left_out(proc, tmp_path) -> None:
    t = tool(proc, tmp_path)
    original = t.sleep

    def sleep(seconds: float) -> None:
        original(seconds)
        for item in (proc / "500").iterdir():
            item.unlink()
        (proc / "500").rmdir()

    t.sleep = sleep
    data = run(t, by="cpu")
    assert "game.exe" in by_name(data)  # its memory was seen; it simply has no CPU figure change
    assert by_name(data)["game.exe"]["cpu_percent"] == 0.0


@pytest.mark.parametrize("arguments", [{"by": "disk"}, {"by": 5}, {"limit": 3}, {"by": "memory", "extra": 1}])
def test_bad_parameters_are_refused(proc, tmp_path, arguments: dict) -> None:
    with pytest.raises(Exception):
        TopApps.Params.model_validate(arguments)


def test_odd_names_are_cleaned(proc, tmp_path) -> None:
    process(proc, 600, "evil\x1b[31m", "/tmp/we\nird\x07name", rss_mb=5, pss_mb=5)
    process(proc, 601, "python", "/usr/bin/python3", rss_mb=5, pss_mb=5, cmdline=["python", "-c", "import os; os.remove('x')"])
    names = [a["name"] for a in run(tool(proc, tmp_path))["apps"]] + [a["name"] for a in run(tool(proc, tmp_path), by="cpu")["apps"]]
    assert all("\x1b" not in n and "\n" not in n and "\x00" not in n and len(n) <= 60 for n in names)
    assert not any("os.remove" in n for n in names)  # code given on the command line is not a name


def test_it_is_offered_with_the_system_tools_and_logs_numbers_only(proc, tmp_path) -> None:
    home = tmp_path / "home"
    home.mkdir()
    policy = Policy.default(home=home, etc=tmp_path / "etc")
    assert "top_apps" in build_registry(policy, assistant=True, groups=("system",)).names()
    assert "top_apps" not in build_registry(policy, assistant=True, groups=("files",)).names()
    registry = build_registry(policy, assistant=True)
    llm = FakeLLM(calls(("top_apps", {})), text("done"))
    Agent(llm, registry, AuditLog(tmp_path / "audit.jsonl")).handle("what is using my resources?")
    sent = json.loads(llm.calls[1]["messages"][-1]["content"])
    assert sent["ok"] is True and sent["result"]["apps"]  # the real /proc of this machine
    assert "python" not in (tmp_path / "audit.jsonl").read_text()  # this test runs under python: app names are not logged
