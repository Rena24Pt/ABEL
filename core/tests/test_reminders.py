"""Tests for reminders (phase 2b, step 5c): persistent systemd user timers and a desktop notification.

Fake `systemctl` and `busctl` scripts record how they were called; no real timer is created
and no real notification is sent.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from kiri_core.agent import Agent, build_registry
from kiri_core.audit import AuditLog
from kiri_core.permissions import Policy
from kiri_core.reminders import Reminders, main
from kiri_core.tools import PermissionLevel, ToolError, ToolRegistry

from fakes import FakeLLM, text

NOW = datetime(2026, 11, 28, 14, 5, 30)


class Recorder:
    def __init__(self, approve: bool = True) -> None:
        self.approve = approve
        self.asked = []

    def confirm(self, request) -> bool:
        self.asked.append(request)
        return self.approve


def script(path: Path, log: Path, exit_code: int = 0) -> Path:
    path.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {log}\nexit {exit_code}\n')
    path.chmod(0o755)
    return path


@pytest.fixture
def dirs(tmp_path: Path) -> dict[str, Path]:
    return {"state": tmp_path / "state/reminders", "units": tmp_path / "units", "log": tmp_path / "calls.log",
            "bin": tmp_path}  # fmt: skip


def make(dirs, *, systemctl_exit: int = 0, busctl_exit: int = 0, python: str = "/opt/my apps/kiri/python") -> Reminders:
    return Reminders(
        state_dir=dirs["state"],
        unit_dir=dirs["units"],
        python=python,
        systemctl=script(dirs["bin"] / "fake-systemctl", dirs["log"], systemctl_exit),
        busctl=script(dirs["bin"] / "fake-busctl", dirs["log"], busctl_exit),
        clock=lambda: NOW,
    )


@pytest.fixture
def reminders(dirs) -> Reminders:
    return make(dirs)


def calls(dirs) -> list[str]:
    return dirs["log"].read_text().splitlines() if dirs["log"].exists() else []


# --- the scheduler -------------------------------------------------------------------


def test_add_writes_the_reminder_and_a_persistent_timer(reminders, dirs) -> None:
    r = reminders.add("Call the dentist", datetime(2026, 11, 29, 18, 0))
    stored = json.loads((dirs["state"] / f"{r.id}.json").read_text())
    assert stored["text"] == "Call the dentist" and stored["due"] == "2026-11-29T18:00:00"
    timer = (dirs["units"] / f"kiri-reminder-{r.id}.timer").read_text()
    assert "OnCalendar=2026-11-29 18:00:00" in timer
    assert "Persistent=true" in timer  # a reminder missed while the PC was off fires at the next login
    assert "WantedBy=timers.target" in timer
    service = (dirs["units"] / f"kiri-reminder-{r.id}.service").read_text()
    assert "Type=oneshot" in service
    assert f'ExecStart="/opt/my apps/kiri/python" -m kiri_core.reminders fire {r.id}' in service  # the space is quoted
    assert calls(dirs) == ["--user daemon-reload", f"--user enable --now kiri-reminder-{r.id}.timer"]


def test_the_reminder_text_never_reaches_a_unit_file(reminders, dirs) -> None:
    nasty = 'x"; ExecStart=/bin/sh -c "touch /tmp/pwned" %n $(id) \n[Service]'
    r = reminders.add(nasty, datetime(2026, 11, 29, 18, 0))
    units = "".join(p.read_text() for p in dirs["units"].iterdir())
    assert "pwned" not in units and "$(id)" not in units
    assert json.loads((dirs["state"] / f"{r.id}.json").read_text())["text"] == nasty  # kept as data only


def test_paths_with_special_characters_are_escaped_for_systemd(dirs) -> None:
    r = make(dirs, python='/weird/50% "quoted" $HOME/python').add("x", datetime(2026, 11, 29, 18, 0))
    service = (dirs["units"] / f"kiri-reminder-{r.id}.service").read_text()
    assert r'ExecStart="/weird/50%% \"quoted\" $$HOME/python" -m' in service


def test_reminder_files_are_private(reminders, dirs) -> None:
    r = reminders.add("x", datetime(2026, 11, 29, 18, 0))
    assert (dirs["state"] / f"{r.id}.json").stat().st_mode & 0o077 == 0
    assert dirs["state"].stat().st_mode & 0o077 == 0


def test_if_systemd_refuses_nothing_is_left_behind(dirs) -> None:
    with pytest.raises(ToolError) as info:
        make(dirs, systemctl_exit=1).add("x", datetime(2026, 11, 29, 18, 0))
    assert info.value.code == "reminder_failed"
    assert not list(dirs["state"].glob("*.json")) and not list(dirs["units"].glob("kiri-reminder-*"))


def test_list_is_sorted_and_marks_overdue_ones(reminders) -> None:
    later = reminders.add("later", datetime(2026, 12, 1, 9, 0))
    sooner = reminders.add("sooner", datetime(2026, 11, 28, 15, 0))
    missed = reminders.add("missed", datetime(2026, 11, 28, 9, 0))
    listed = reminders.list()
    assert [r.id for r in listed] == [missed.id, sooner.id, later.id]
    assert [r.due < NOW for r in listed] == [True, False, False]


def test_cancel_removes_the_timer_and_the_reminder(reminders, dirs) -> None:
    r = reminders.add("x", datetime(2026, 11, 29, 18, 0))
    reminders.cancel(r.id)
    assert reminders.list() == []
    assert not list(dirs["units"].glob("kiri-reminder-*"))
    assert f"--user disable --now kiri-reminder-{r.id}.timer" in calls(dirs)


@pytest.mark.parametrize("bad", ["nope", "../../etc/passwd", "", "ABCDEF123456", "a" * 13])
def test_ids_are_strict(reminders, bad: str) -> None:
    with pytest.raises(ToolError):
        reminders.cancel(bad)
    assert reminders.fire(bad) != 0


def test_fire_sends_a_notification_and_cleans_up(reminders, dirs) -> None:
    r = reminders.add("Call <b>the</b> dentist & smile", datetime(2026, 11, 29, 18, 0))
    dirs["log"].unlink()
    assert reminders.fire(r.id) == 0
    notify = next(line for line in calls(dirs) if "Notify" in line)
    assert "org.freedesktop.Notifications" in notify and "Mr. Kiri" in notify
    assert "Call &lt;b&gt;the&lt;/b&gt; dentist &amp; smile" in notify  # markup in the text is shown, not interpreted
    assert reminders.list() == [] and not list(dirs["units"].glob("kiri-reminder-*"))
    assert f"--user disable --now kiri-reminder-{r.id}.timer" in calls(dirs)


def test_a_reminder_that_could_not_be_shown_is_kept(dirs) -> None:
    broken = make(dirs, busctl_exit=1)
    r = broken.add("x", datetime(2026, 11, 29, 18, 0))
    assert broken.fire(r.id) != 0
    assert [x.id for x in broken.list()] == [r.id]


def test_fire_of_an_unknown_reminder(reminders) -> None:
    assert reminders.fire("0123456789ab") != 0


def test_command_line_fire_with_an_unknown_id_fails_quietly(dirs) -> None:
    assert main(["fire", "0123456789ab", "--state", str(dirs["state"]), "--units", str(dirs["units"])]) == 1


# --- the tools -----------------------------------------------------------------------


@pytest.fixture
def registry(tmp_path: Path, reminders: Reminders) -> ToolRegistry:
    home = tmp_path / "home"
    home.mkdir()
    return build_registry(Policy.default(home=home, etc=tmp_path / "etc"), reminders=reminders)


def ask(registry, tool: str, confirmer=None, /, **args):
    return registry.call(tool, args, confirm=confirmer)


def refused(registry, tool: str, confirmer=None, /, **args) -> ToolError:
    with pytest.raises(ToolError) as info:
        registry.call(tool, args, confirm=confirmer)
    return info.value


def test_levels(registry) -> None:
    assert registry.level_of("add_reminder") is PermissionLevel.CHANGE
    assert registry.level_of("cancel_reminder") is PermissionLevel.CHANGE
    assert registry.level_of("list_reminders") is PermissionLevel.READ


def test_a_time_later_today(registry, reminders) -> None:
    confirmer = Recorder()
    ask(registry, "add_reminder", confirmer, text="Call the dentist", time="18:00")
    [r] = reminders.list()
    assert r.due == datetime(2026, 11, 28, 18, 0)
    details = dict(confirmer.asked[0].details)
    assert details["Reminder"] == "Call the dentist"
    assert "Saturday 28 November 2026, 18:00" in details["When"] and "3 h 54 min" in details["When"]


def test_a_time_that_already_passed_today_means_tomorrow(registry, reminders) -> None:
    ask(registry, "add_reminder", Recorder(), text="Stand-up", time="9:00")
    assert reminders.list()[0].due == datetime(2026, 11, 29, 9, 0)


def test_an_explicit_date(registry, reminders) -> None:
    ask(registry, "add_reminder", Recorder(), text="Renew the domain", time="10:30", date="2026-12-05")
    assert reminders.list()[0].due == datetime(2026, 12, 5, 10, 30)


def test_in_some_minutes(registry, reminders) -> None:
    ask(registry, "add_reminder", Recorder(), text="Tea is ready", in_minutes=20)
    assert reminders.list()[0].due == datetime(2026, 11, 28, 14, 26)  # rounded up to the next full minute


@pytest.mark.parametrize(
    "args",
    [
        {"text": "x"},  # no time at all
        {"text": "x", "time": "18:00", "in_minutes": 5},  # two different times
        {"text": "x", "date": "2026-12-05"},  # a date needs a time
        {"text": "x", "time": "25:00"},
        {"text": "x", "time": "18:00", "date": "2026-02-30"},
        {"text": "x", "time": "18:00", "date": "2020-01-01"},  # in the past
        {"text": "x", "time": "18:00", "date": "2031-01-01"},  # too far away
        {"text": "   ", "time": "18:00"},
        {"text": "x", "time": "6pm"},
    ],
)
def test_bad_reminders_are_refused_before_asking(registry, reminders, args) -> None:
    confirmer = Recorder()
    assert refused(registry, "add_reminder", confirmer, **args).code == "invalid_arguments"
    assert confirmer.asked == [] and reminders.list() == []


@pytest.mark.parametrize("confirmer", [None, Recorder(False)])
def test_no_reminder_without_a_yes(registry, reminders, dirs, confirmer) -> None:
    assert refused(registry, "add_reminder", confirmer, text="x", time="18:00").code in ("needs_confirmation", "declined")
    assert reminders.list() == [] and calls(dirs) == []


def test_reminder_text_is_one_clean_line(registry, reminders) -> None:
    ask(registry, "add_reminder", Recorder(), text="Call\x1b[2J the\n dentist\t now", time="18:00")
    assert reminders.list()[0].text == "Call[2J the dentist now"


def test_list_and_cancel_through_the_tools(registry, reminders) -> None:
    ask(registry, "add_reminder", Recorder(), text="Call the dentist", time="18:00")
    [listed] = ask(registry, "list_reminders").data["reminders"]
    assert listed["text"] == "Call the dentist" and listed["due"] == "2026-11-28 18:00" and listed["overdue"] is False
    confirmer = Recorder()
    ask(registry, "cancel_reminder", confirmer, id=listed["id"])
    assert "Call the dentist" in dict(confirmer.asked[0].details)["Reminder"]
    assert reminders.list() == []


def test_cancel_of_an_unknown_reminder_is_refused_before_asking(registry) -> None:
    confirmer = Recorder()
    assert refused(registry, "cancel_reminder", confirmer, id="0123456789ab").code == "not_found"
    assert confirmer.asked == []


def test_the_model_is_told_the_date_and_time(tmp_path, reminders) -> None:
    home = tmp_path / "home2"
    home.mkdir()
    policy = Policy.default(home=home, etc=tmp_path / "etc")
    llm = FakeLLM(text("ok"))
    Agent(llm, build_registry(policy, reminders=reminders), AuditLog(tmp_path / "audit.jsonl"), clock=lambda: NOW).handle("hi")
    prompt = llm.calls[0]["messages"][0]["content"]
    assert "Saturday, 28 November 2026, 14:05" in prompt
    assert "add_reminder" in prompt


def test_files_that_are_not_reminders_are_not_listed(reminders, dirs) -> None:
    real = reminders.add("real one", datetime(2026, 11, 29, 18, 0))
    (dirs["state"] / "notes-about-reminders.json").write_text('{"text": "planted", "due": "2026-11-29T18:00:00"}')
    (dirs["state"] / "broken.json").write_text("not json")
    assert [r.id for r in reminders.list()] == [real.id]
