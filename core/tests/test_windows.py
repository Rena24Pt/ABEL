"""The owner's other terminal windows: listed, and gone to with a click. Nothing is read from them."""

import json
import os

import pytest

from abel_core.desk_store import DeskError
from abel_core.windows import Windows


def client(address="0x55a1", cls="com.mitchellh.ghostty", pid=100, title="a title", workspace="3", **more):
    return {"address": address, "class": cls, "pid": pid, "title": title, "workspace": {"id": 3, "name": workspace}, "mapped": True, **more}


class Proc:
    """A /proc made of a few processes: pid -> (parent, name, has a terminal, the group in front)."""

    def __init__(self, root):
        self.root = root

    def add(self, pid, parent, name="bash", tty=True, front=None, cwd=None):
        folder = self.root / str(pid)
        folder.mkdir(parents=True)
        (folder / "stat").write_text(f"{pid} ({name}) S {parent} {pid} {pid} {34816 if tty else 0} {front or pid if tty else -1} 0 0\n")
        (folder / "comm").write_text(name + "\n")
        if cwd is not None:
            cwd.mkdir(exist_ok=True, parents=True)
            (folder / "cwd").symlink_to(cwd)


@pytest.fixture
def proc(tmp_path):
    return Proc(tmp_path / "proc")


class Hypr:
    def __init__(self, *clients, shown=()):
        self.clients, self.shown, self.told = list(clients), shown, []

    def __call__(self, argv):
        if argv[-1] == "clients":
            return json.dumps(self.clients)
        self.told.append(argv)
        return "ok"


def windows(hypr, proc, tmp_path):
    return Windows(lambda: hypr.shown, run=hypr, proc=proc.root, home=tmp_path / "me")


def told(found):
    return [(w.id, w.name, w.program, w.workspace) for w in found.look()]


def test_only_terminals_are_listed(proc, tmp_path):
    hypr = Hypr(client("0x1", "librewolf"), client("0x2", "kitty", pid=5), client("0x3", "org.kde.dolphin"))
    assert told(windows(hypr, proc, tmp_path)) == [("0x2", "a title", "kitty", "3")]


def test_one_window_of_its_own_is_named_by_its_folder(proc, tmp_path):
    proc.add(100, 1, "ghostty", tty=False)
    proc.add(101, 100, "bash", cwd=tmp_path / "me" / "packet-lab", front=102)
    proc.add(102, 101, "htop")
    assert told(windows(Hypr(client()), proc, tmp_path)) == [("0x55a1", "packet-lab", "htop", "3")]


def test_the_home_folder_is_not_called_by_the_owners_name(proc, tmp_path):
    proc.add(100, 1, "ghostty", tty=False)
    proc.add(101, 100, "bash", cwd=tmp_path / "me")
    assert told(windows(Hypr(client()), proc, tmp_path))[0][1:3] == ("~", "bash")


def test_several_windows_or_shells_in_one_process_keep_their_titles(proc, tmp_path):
    proc.add(100, 1, "ghostty", tty=False)
    proc.add(101, 100, "bash", cwd=tmp_path / "one")
    two = Hypr(client("0x1", title="one"), client("0x2", title="two"))
    assert [w[1] for w in told(windows(two, proc, tmp_path))] == ["one", "two"]
    proc.add(102, 100, "bash", cwd=tmp_path / "two")  # one window with two tabs
    assert [w[1] for w in told(windows(Hypr(client()), proc, tmp_path))] == ["a title"]


def test_one_that_shows_a_session_of_abels_is_left_out(proc, tmp_path):
    proc.add(100, 1, "ghostty", tty=False)
    proc.add(101, 100, "bash", cwd=tmp_path / "lab")
    proc.add(102, 101, "tmux: client")
    proc.add(200, 1, "kitty", tty=False)
    hypr = Hypr(client("0x1"), client("0x2", "kitty", pid=200), shown=(102, 999))
    assert [w[0] for w in told(windows(hypr, proc, tmp_path))] == ["0x2"]


def test_a_title_is_cleaned_and_cut(proc, tmp_path):
    found = told(windows(Hypr(client(title="a\x1b[31m\nb" + "x" * 99), client("0x2", title="  ")), proc, tmp_path))
    assert "\x1b" not in found[0][1] and "\n" not in found[0][1] and len(found[0][1]) == 60
    assert found[1][1] == "ghostty"


def test_go_focuses_exactly_that_window(proc, tmp_path):
    hypr = Hypr(client("0x55a1"))
    windows(hypr, proc, tmp_path).go("0x55a1")
    assert [argv[1:] for argv in hypr.told] == [["dispatch", 'hl.dsp.focus({ window = "address:0x55a1" })']]


@pytest.mark.parametrize("bad", ["", "0xzz", "0x1", '0x55a1" }) os.execute("x', "0x55a1\n", "55a1", "0x" + "1" * 17])
def test_go_takes_only_what_a_fresh_look_has(proc, tmp_path, bad):
    hypr = Hypr(client("0x55a1"), client("0x1", "librewolf"))
    with pytest.raises(DeskError) as e:
        windows(hypr, proc, tmp_path).go(bad)
    assert e.value.code == "not_found" and hypr.told == []


@pytest.mark.parametrize("answer", [None, "", "no", "{}", "[1, {}]", '[{"address": 5, "class": "kitty"}]'])
def test_no_hyprland_or_an_odd_one_is_an_empty_list(proc, tmp_path, answer):
    assert Windows(lambda: (), run=lambda argv: answer, proc=proc.root, home=tmp_path).look() == []


def test_abels_own_window_is_gone_to_by_name_and_never_listed(proc, tmp_path):
    hypr = Hypr(client("0xabc", "dev.abel.avatar"), client("0x2", "kitty", pid=5))
    found = windows(hypr, proc, tmp_path)
    found.go("app")
    assert hypr.told == [["hyprctl", "dispatch", 'hl.dsp.focus({ window = "address:0xabc" })']]
    assert [w.id for w in found.look()] == ["0x2"]
    with pytest.raises(DeskError):
        found.go("0xabc")
    with pytest.raises(DeskError):
        windows(Hypr(client("0x2", "kitty")), proc, tmp_path).go("app")


def test_the_folder_of_a_window_is_known_when_it_is_sure(proc, tmp_path):
    proc.add(5, 1, "kitty", tty=False)
    proc.add(6, 5, "bash", cwd=tmp_path / "my lab")
    proc.add(7, 1, "ghostty", tty=False)
    proc.add(8, 7, "bash", cwd=tmp_path / "web")
    proc.add(9, 7, "bash", cwd=tmp_path / "api")
    found = windows(Hypr(client("0x1", "kitty", pid=5), client("0x2", "com.mitchellh.ghostty", pid=7)), proc, tmp_path)
    assert [one.here for one in found.look()] == [True, False]
    assert found.folder("0x1") == str(tmp_path / "my lab")
    for window, code in (("0x2", "bad_folder"), ("0x9", "not_found"), ("app", "not_found")):
        with pytest.raises(DeskError) as refused:
            found.folder(window)
        assert refused.value.code == code


def test_a_folder_whose_name_is_no_text_breaks_nothing(proc, tmp_path):
    proc.add(5, 1, "kitty", tty=False)
    proc.add(6, 5, "bash", cwd=tmp_path / os.fsdecode(b"lab\xff"))
    found = windows(Hypr(client("0x1", "kitty", pid=5)), proc, tmp_path)
    (one,) = found.look()
    assert one.here is False
    json.dumps(one.name, ensure_ascii=False).encode()
    with pytest.raises(DeskError):
        found.folder("0x1")
