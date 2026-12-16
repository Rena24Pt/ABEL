import subprocess

import pytest
from conftest import wait_for

from abel_core.screen import MODES, Control, Event, restore, unescaped
from abel_core.tmux import target

ESC = b"\x1b"


def test_unescaped():
    assert unescaped(rb"a\033[1m\134n" + "é".encode()) == b"a" + ESC + b"[1m" + bytes([92]) + b"n" + "é".encode()
    assert unescaped(rb"\015\012") == b"\r\n"


def test_a_screen_cannot_end_its_own_reply():
    control = Control()
    lines = [b"%begin 5 7 1", b"%end 5 6 1", b"%output %0 x", b"%end 5 7 1"]
    assert [control.feed(line) for line in lines] == [None, None, None, Event("reply", b"%end 5 6 1\n%output %0 x")]


def test_an_error_is_told_as_one():
    control = Control()
    assert [control.feed(line) for line in (b"%begin 5 7 1", b"no such thing", b"%error 5 7 1")][-1] == Event("error", b"no such thing")


def test_an_empty_reply():
    control = Control()
    control.feed(b"%begin 1 2 0")
    assert control.feed(b"%end 1 2 0") == Event("reply", b"")


@pytest.mark.parametrize("line, event", [
    (rb"%output %0 a\015 : b", Event("output", b"a\r : b", "%0")),
    (rb"%extended-output %3 12 : a : b", Event("output", b"a : b", "%3")),
    (b"%pause %0", Event("pause", b"", "%0")),
    (b"%subscription-changed end $0 @0 0 %0 : 1 3", Event("changed", b"1 3", "%0")),
    (b"%exit", Event("exit")),
    (b"%exit server exited", Event("exit")),
    (b"%window-renamed @0 x", None),
    (b"", None),
    (b"%output", None),
    (b"%extended-output %0", None),
])  # fmt: skip
def test_the_lines_of_control_mode(line, event):
    assert Control().feed(line) == event


def trimmed(screen):
    """Without the plain blanks at the ends of lines; a coloured bar keeps its colour."""
    return [line.rstrip(b" ") for line in screen.split(b"\n")]


def look(tmux, name):
    def ask(*arguments):
        return subprocess.run(tmux.argv(*arguments), capture_output=True, check=True, timeout=5).stdout.removesuffix(b"\n")

    modes = dict(zip(MODES, ask("display-message", "-p", "-t", target(name), "\t".join(f"#{{{mode}}}" for mode in MODES)).decode().split("\t"), strict=True))
    parts = [ask("capture-pane", "-p", "-e", "-N", *more, "-t", target(name)) for more in (("-S", "-", "-E", "-1"), ("-a", "-q"), ())]
    return modes, parts


@pytest.mark.parametrize("what", [
    "seq 60",
    r"printf '\033[1;31mred\033[0m \342\224\200 \303\251\n'; seq 3",
    r"printf '%100s|\n' x; printf 'ab\033[3;9H'",
    r"printf '\033[5;10r\033[7;3H\033[?25l\033[?7l\033[4h'",
    r"seq 50; printf 'before\033[?1049h\033[H\033[42mgreen\033[0m\033[?1h\033=\033[?1002h\033[?1006h\033[?2004h\033[9;9H'",
    r"printf '\033[?6h'",
    r"printf '\033[44m\033[K\033[0m\nplain\n'",
    r"printf '\033(0lqqk\033(B lqqk \033)0\016x\017x'",
    "true",
])  # fmt: skip
def test_a_restored_screen_is_the_same_screen(tmux, tmp_path, what):
    tmux.ensure()
    tmux.start("t1", str(tmp_path), ["sh", "-c", f"stty -echo; {what}; touch shown; exec sleep 60"], (80, 24))
    wait_for((tmp_path / "shown").exists)
    wait_for(lambda: tmux.panes()[0].program == "sleep")
    modes, parts = look(tmux, "t1")
    (tmp_path / "bytes").write_bytes(restore(modes, *parts))
    tmux.start("t2", str(tmp_path), ["sh", "-c", "stty -echo -opost; cat bytes; touch again; exec sleep 60"], (80, 24))
    wait_for((tmp_path / "again").exists)
    wait_for(lambda: tmux.panes()[1].program == "sleep")
    modes_again, parts_again = look(tmux, "t2")
    assert trimmed(parts_again[2]) == trimmed(parts[2])
    assert trimmed(parts_again[1]) == trimmed(parts[1])
    if modes["history_size"] != "0":
        assert trimmed(parts_again[0]) == trimmed(parts[0])
    assert modes_again == modes


def test_modes_that_are_missing_are_those_of_a_fresh_terminal():
    assert restore({}, b"", b"", b"x") == ESC + b"c" + ESC + b"[3J" + b"x" + ESC + b"[1;1H"
