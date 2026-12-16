import os
import stat
import subprocess

import pytest
from conftest import wait_for

from abel_core import tmux as module
from abel_core.desk_store import DeskError
from abel_core.tmux import Tmux, quoted


@pytest.mark.parametrize("given, kept", [("a", "a"), ("a;", "a\\;"), (";", "\\;"), ("a;b", "a;b"), ("", "")])
def test_quoted(given, kept):
    assert quoted(given) == kept


def where(tmux):
    return subprocess.run(tmux.argv("display-message", "-p", "-t", "=abel-t1:", "#{pane_current_path}"), capture_output=True, text=True).stdout[:-1]


def test_a_folder_named_like_a_tmux_command_is_only_a_folder(tmux, tmp_path):
    folder = tmp_path / "x #(touch pwned) #{pid} ;"
    folder.mkdir()
    tmux.ensure()
    tmux.start("t1", str(folder), ["cat", "-"])
    wait_for(lambda: where(tmux) == str(folder))
    assert not list(tmp_path.rglob("pwned"))


def test_a_folder_that_begins_with_a_dash(tmux, tmp_path):
    (tmp_path / "-d").mkdir()
    tmux.ensure()
    tmux.start("t1", str(tmp_path / "-d"), ["cat", "-"])
    wait_for(lambda: where(tmux) == str(tmp_path / "-d"))


def test_a_command_that_ends_in_a_semicolon_is_one_argument(tmux, tmp_path):
    tmux.ensure()
    tmux.start("t1", str(tmp_path), ["sh", "-c", 'printf "%s|%s" "$1" "$2" > out', "x", "kill-server ;", ";"])
    wait_for(lambda: (tmp_path / "out").exists() and (tmp_path / "out").read_text() == "kill-server ;|;")


def test_an_exit_code_is_kept(tmux, tmp_path):
    tmux.ensure()
    tmux.start("t1", str(tmp_path), ["sh", "-c", "exit 3"])
    pane = wait_for(lambda: next((p for p in tmux.panes() if p.dead), None))
    assert (pane.name, pane.code) == ("t1", 3)


def test_t1_is_not_t10(tmux, tmp_path):
    tmux.ensure()
    for name in ("t1", "t10"):
        tmux.start(name, str(tmp_path), ["cat", "-"])
    tmux.kill("t1")
    tmux.kill("t1")  # gone already: no error
    assert [pane.name for pane in tmux.panes()] == ["t10"]


def test_a_program_of_one_part_would_go_through_a_shell(tmux, tmp_path):
    with pytest.raises(ValueError):
        tmux.start("t1", str(tmp_path), ["cat"])


def test_only_sessions_of_abels_are_seen(tmux, tmp_path):
    tmux.ensure()
    subprocess.run(tmux.argv("new-session", "-d", "-s", "mine", "cat", "-"), check=True)
    tmux.start("t1", str(tmp_path), ["cat", "-"])
    assert [pane.name for pane in tmux.panes()] == ["t1"]


def test_no_server_is_an_empty_list_and_silence_is_none(tmux, monkeypatch):
    assert tmux.panes() == []
    tmux.ensure()
    assert tmux.panes() == []

    def silent(*a, **k):
        raise subprocess.TimeoutExpired("tmux", 3)

    monkeypatch.setattr(Tmux, "_run", silent)
    assert tmux.panes() is None


def test_a_server_that_died_is_started_again(tmux, tmp_path):
    tmux.ensure()
    subprocess.run(tmux.argv("kill-server"), check=True)
    wait_for(lambda: tmux.panes() == [])
    tmux.ensure()
    tmux.start("t1", str(tmp_path), ["cat", "-"])
    assert len(tmux.panes()) == 1


def test_the_terminal_knows_its_name_and_no_secret(tmux, tmp_path, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-a-real-one")
    monkeypatch.setenv("TMUX", "/elsewhere,1,0")
    tmux.ensure()
    tmux.start("t1", str(tmp_path), ["sh", "-c", "env > out.part; mv out.part out"])
    wait_for((tmp_path / "out").exists)
    env = (tmp_path / "out").read_text()
    assert "ABEL_TERMINAL=t1\n" in env and "OPENROUTER_API_KEY" not in env and "/elsewhere" not in env


def test_the_socket_stands_in_a_folder_of_its_own(tmux):
    tmux.ensure()
    assert stat.S_IMODE(os.stat(tmux.socket.parent).st_mode) == 0o700


def test_the_server_is_started_as_a_unit_of_its_own(tmp_path, monkeypatch):
    ran = []

    def run(argv, **kw):
        ran.append(argv)
        return subprocess.CompletedProcess(argv, 1 if len(ran) == 1 else 0, "", "no server running on x")

    monkeypatch.setattr(module.subprocess, "run", run)
    Tmux(tmp_path / "run" / "tmux.sock").ensure()
    start = ran[1]
    assert start[0].endswith("systemd-run") and {"--user", "--collect", "--unit=abel-terminals"} <= set(start)
    assert start[start.index("--") + 1:][:2] == ["tmux", "-D"]


def test_a_server_that_does_not_come_is_said(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "START_WAIT_S", 0.1)
    with pytest.raises(DeskError) as e:
        Tmux(tmp_path / "run" / "tmux.sock", launch=lambda argv: None).ensure()
    assert e.value.code == "no_tmux"


def test_a_folder_cannot_speak_for_another_terminal(tmux, tmp_path):
    folder = tmp_path / "x\nabel-t2\t1\t0\tsh\tz"
    folder.mkdir()
    tmux.ensure()
    tmux.start("t1", str(folder), ["sleep", "60"])
    tmux.start("t2", str(tmp_path), ["sleep", "60"])
    assert [(pane.name, pane.dead) for pane in tmux.panes()] == [("t1", False), ("t2", False)]


def test_without_a_locale_it_still_sees_them(tmux, tmp_path, monkeypatch):
    tmux.ensure()
    tmux.start("t1", str(tmp_path), ["sleep", "60"])
    for name in ("LC_ALL", "LC_CTYPE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANG", "C")
    assert [pane.name for pane in tmux.panes()] == ["t1"]


def test_an_answer_that_cannot_be_read_is_no_answer(tmux, monkeypatch):
    monkeypatch.setattr(Tmux, "_run", lambda *a, **k: subprocess.CompletedProcess([], 0, "abel-t1_0__sh_1\n", ""))
    assert tmux.panes() is None


def test_a_program_cannot_give_itself_an_endless_name(tmux, monkeypatch):
    line = "abel-t1\t0\t\t1\t" + "x" * 100_000 + "\n"
    monkeypatch.setattr(Tmux, "_run", lambda *a, **k: subprocess.CompletedProcess([], 0, line, ""))
    (pane,) = tmux.panes()
    assert len(pane.program) == 60


def test_attaching_never_starts_a_server(tmux):
    tmux.socket.parent.mkdir()
    done = subprocess.run(tmux.argv("attach-session", "-t", "=abel-t1"), capture_output=True, text=True, timeout=5)
    assert done.returncode and not tmux.socket.exists()
