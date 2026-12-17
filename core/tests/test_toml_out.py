"""Tests for writing settings files: TOML text from plain data, replaced atomically, with what was there kept."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

import pytest

from abel_core import toml_out


def test_what_is_written_reads_back_the_same() -> None:
    tables = {"cloud": {"currency": "EUR", "budget_per_day": 2.0, "workspace": "~/Abel Work", "allowed_domains": ["a.example", "b.example"], "skip": None, "n": 3, "on": True},
              "brains.claude": {"kind": "claude-code", "local_only": False}, "empty": {}}  # fmt: skip
    text = toml_out.dumps(tables, "Budgets and the workspace.\nExplained in /guide cloud.")
    assert text.startswith(toml_out.HEADER_MARK + "\n# Budgets and the workspace.\n# Explained in /guide cloud.\n")
    assert tomllib.loads(text) == {"cloud": {"currency": "EUR", "budget_per_day": 2.0, "workspace": "~/Abel Work", "allowed_domains": ["a.example", "b.example"], "n": 3, "on": True},
                                   "brains": {"claude": {"kind": "claude-code", "local_only": False}}, "empty": {}}  # fmt: skip
    assert text.index("[cloud]") < text.index("[brains.claude]") and text.index("currency") < text.index("budget_per_day")  # the order given


@pytest.mark.parametrize("nasty", ['a"b', "a\\b", "line\nbreak", "tab\there", "[section]", "x = 1", "é ünï", "", "#", "'''", "\x00\x1b[31m", "\r\n", " ", "\x7f"])
def test_text_cannot_add_lines_or_keys_of_its_own(nasty) -> None:
    text = toml_out.dumps({"t": {"k": nasty, "l": [nasty, "plain"]}}, "about\n[evil]\nx = 1")
    assert tomllib.loads(text) == {"t": {"k": nasty, "l": [nasty, "plain"]}}  # the comment added no table either


@pytest.mark.parametrize("bad", [{"t": {"k": {"a": 1}}}, {"t": {"k": [1, 2]}}, {"t": {"k": float("nan")}}, {"t": {"k": float("inf")}}, {"t": {"bad key": 1}},
                                 {"bad table!": {"k": 1}}, {"t": {"k": [["a"]]}}, {"t": {"k": b"bytes"}}, {"t": {"": 1}}, {"a..b": {"k": 1}}])  # fmt: skip
def test_what_cannot_be_written_safely_is_refused(bad) -> None:
    with pytest.raises(ValueError):
        toml_out.dumps(bad, "x")


def test_the_first_write_keeps_the_hand_written_file_once_and_every_write_keeps_the_last_version(tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "cloud.toml"
    path.parent.mkdir()
    path.write_text('# my own notes\n[cloud]\ncurrency = "EUR"\n')
    toml_out.write(path, toml_out.dumps({"cloud": {"currency": "USD"}}, "x"))
    by_hand, bak = path.parent / "cloud.toml.by-hand", path.parent / "cloud.toml.bak"
    assert by_hand.read_text().startswith("# my own notes") and bak.read_text().startswith("# my own notes")
    toml_out.write(path, toml_out.dumps({"cloud": {"currency": "GBP"}}, "x"))
    assert by_hand.read_text().startswith("# my own notes")  # kept once, not replaced
    assert 'currency = "USD"' in bak.read_text() and 'currency = "GBP"' in path.read_text()
    for file in (path, bak, by_hand):
        assert (file.stat().st_mode & 0o777) == 0o600, file
    toml_out.restore(path)
    assert 'currency = "USD"' in path.read_text() and (path.stat().st_mode & 0o777) == 0o600
    assert sorted(p.name for p in path.parent.iterdir()) == ["cloud.toml", "cloud.toml.bak", "cloud.toml.by-hand"]  # no temporary file left


def test_a_new_file_is_simply_created_in_a_private_folder(tmp_path: Path) -> None:
    path = tmp_path / "new" / "deep" / "voice.toml"
    toml_out.write(path, toml_out.dumps({"voice": {"volume": 0.4}}, "x"))
    assert tomllib.loads(path.read_text()) == {"voice": {"volume": 0.4}} and (path.stat().st_mode & 0o777) == 0o600
    assert (path.parent.stat().st_mode & 0o777) == 0o700
    assert [p.name for p in path.parent.iterdir()] == ["voice.toml"]  # nothing to back up, nothing by hand
    with pytest.raises(OSError):
        toml_out.restore(path)  # there is no earlier version to put back


def test_a_symlink_in_the_way_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "elsewhere.txt"
    real.write_text("not a settings file\n")
    path = tmp_path / "cloud.toml"
    path.symlink_to(real)
    with pytest.raises(OSError):
        toml_out.write(path, "x = 1\n")
    assert real.read_text() == "not a settings file\n" and path.is_symlink()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["cloud.toml", "elsewhere.txt"]


def test_a_write_that_fails_leaves_the_file_as_it_was(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "cloud.toml"
    path.write_text(toml_out.HEADER_MARK + "\n[cloud]\ncurrency = \"EUR\"\n")

    def fail(*args, **kwargs):
        raise OSError("disk full")

    real_replace = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: fail() if str(b) == str(path) else real_replace(a, b))
    with pytest.raises(OSError):
        toml_out.write(path, "[cloud]\ncurrency = \"USD\"\n")
    assert 'currency = "EUR"' in path.read_text()
    assert not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp") or p.name.startswith(".")]


def test_a_file_he_wrote_himself_is_not_kept_as_hand_written(tmp_path: Path) -> None:
    path = tmp_path / "cloud.toml"
    toml_out.write(path, toml_out.dumps({"cloud": {"currency": "EUR"}}, "x"))
    toml_out.write(path, toml_out.dumps({"cloud": {"currency": "USD"}}, "x"))
    assert not (tmp_path / "cloud.toml.by-hand").exists() and (tmp_path / "cloud.toml.bak").exists()


def test_the_first_hand_written_file_is_the_one_kept(tmp_path: Path) -> None:
    path = tmp_path / "cloud.toml"
    path.write_text("# the first, by hand\n[cloud]\n")
    toml_out.write(path, toml_out.dumps({"cloud": {"currency": "USD"}}, "x"))
    path.write_text("# edited by hand again, later\n[cloud]\n")  # the owner replaced her file with their own once more
    toml_out.write(path, toml_out.dumps({"cloud": {"currency": "GBP"}}, "x"))
    assert (tmp_path / "cloud.toml.by-hand").read_text().startswith("# the first, by hand")
    assert (tmp_path / "cloud.toml.bak").read_text().startswith("# edited by hand again")  # and the later one is the backup


def test_a_temporary_file_a_crash_left_is_swept(tmp_path: Path) -> None:
    import os
    import subprocess

    dead = subprocess.Popen(["true"])
    dead.wait()  # a pid that has ended
    left = tmp_path / f".policy.toml.{dead.pid}.tmp"
    left.write_text("half")
    alive = tmp_path / f".policy.toml.{os.getppid()}.tmp"  # another writer still at work
    alive.write_text("busy")
    toml_out.write(tmp_path / "policy.toml", "[a]\nb = 1\n")
    assert not left.exists() and alive.exists()
    odd = tmp_path / ".policy.toml.²3.tmp"  # digits int() refuses: left alone, and the write goes on
    odd.write_text("x")
    toml_out.write(tmp_path / "policy.toml", "[a]\nb = 2\n")
    assert odd.exists()
