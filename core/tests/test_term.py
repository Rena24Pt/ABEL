"""`abel term`: a shell the core starts, shown in the terminal it was typed in."""

import json
import os
import pty
import socket
import subprocess
import threading

import pytest
from conftest import wait_for

from abel_core import cli


class Execd(Exception):
    pass


@pytest.fixture
def core(tmp_path, monkeypatch):
    """A core that answers one request; ``asked`` is what it got."""
    for name in ("TMUX", "ABEL_TERMINAL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    asked = []

    def answers(reply):
        server = socket.socket(socket.AF_UNIX)
        server.bind(str(tmp_path / "abel-notify.sock"))
        server.listen()

        def serve():
            conn, _ = server.accept()
            asked.append(json.loads(conn.makefile().readline()))
            conn.sendall(json.dumps(reply).encode() + b"\n")
            conn.close()
            server.close()

        threading.Thread(target=serve, daemon=True).start()
        return asked

    return answers


def test_term_attaches_to_what_the_core_started(core, monkeypatch, tmp_path):
    attach = ["tmux", "-S", "/x y/tmux.sock", "attach-session", "-t", "=abel-t3"]
    asked = core({"type": "term_ready", "terminal": "t3", "attach": attach})
    ran = []

    def execvp(program, argv):
        ran.append((program, argv))
        raise Execd

    monkeypatch.setattr(os, "execvp", execvp)
    (tmp_path / "lab").mkdir()
    monkeypatch.chdir(tmp_path)
    with pytest.raises(Execd):
        cli.main(["term", "lab"])
    assert asked == [{"type": "term", "folder": str(tmp_path / "lab")}] and ran == [("tmux", attach)]


def test_term_says_what_the_core_refused(core, capsys):
    core({"type": "error", "code": "bad_folder", "message": "That folder is not there, or cannot be opened."})
    assert cli.main(["term", "/no/such"]) == 1
    assert capsys.readouterr().err == "abel: That folder is not there, or cannot be opened.\n"


@pytest.mark.parametrize("name", ["TMUX", "ABEL_TERMINAL"])
def test_term_does_not_nest(core, monkeypatch, capsys, name):
    asked = core({})
    monkeypatch.setenv(name, "1")
    assert cli.main(["term"]) == 2
    assert capsys.readouterr().err.count("\n") == 1 and asked == []


def test_term_without_a_core(tmp_path, monkeypatch, capsys):
    for name in ("TMUX", "ABEL_TERMINAL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert cli.main(["term"]) == 1
    assert capsys.readouterr().err == "abel: ABEL is not running.\n"


def test_term_takes_one_folder(capsys):
    assert cli.main(["term", "a", "b"]) == 2


def test_exit_gives_the_terminal_back(tmux, tmp_path):
    """The shell's end lets go of whoever is attached to it, and of nobody else; ABEL's own line stays to read the last screen."""
    tmux.ensure()
    for name in ("t1", "t2"):
        tmux.start(name, str(tmp_path), ["sh", "-c", "read x; exit 3"])
    attached = []
    for name in ("t1", "t2"):
        _, theirs = pty.openpty()
        attached.append(subprocess.Popen(tmux.argv("attach-session", "-t", f"=abel-{name}"), stdin=theirs, stdout=theirs, stderr=theirs,
                                         start_new_session=True, env={**os.environ, "TERM": "xterm"}))  # fmt: skip
    control = subprocess.Popen(tmux.argv("-C", "attach-session", "-t", "=abel-t1"), stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def clients():
        listed = subprocess.run(tmux.argv("list-clients", "-F", "#{client_session} #{client_control_mode}"), capture_output=True, text=True)
        return sorted(listed.stdout.splitlines())

    try:
        wait_for(lambda: clients() == ["abel-t1 0", "abel-t1 1", "abel-t2 0"])
        subprocess.run(tmux.argv("send-keys", "-t", "=abel-t1:", "Enter"), check=True)
        wait_for(lambda: clients() == ["abel-t1 1", "abel-t2 0"])
        assert {pane.name: pane.code for pane in tmux.panes()} == {"t1": 3, "t2": None}
    finally:
        control.stdin.close()
        control.wait(5)
        for name in ("t1", "t2"):
            subprocess.run(tmux.argv("detach-client", "-s", f"=abel-{name}"), capture_output=True)
        for client in attached:
            client.wait(5)
