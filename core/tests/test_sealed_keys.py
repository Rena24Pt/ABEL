"""Tests for sealed API keys: stored encrypted, opened only here, never left in the clear."""

from __future__ import annotations

import base64
import shutil
import stat
from pathlib import Path

import pytest

from kiri_core import keys
from kiri_core.brains import BrainError
from kiri_core.keys import has_key, is_sealed, migrate, read_key, save_key

KEY = "sk-" + "test" * 6 + "-0123456789"  # assembled: a fake, shaped like a key
OTHER = "sk-" + "another" * 4 + "-98765"


class FakeSealer:
    """Stands in for systemd: "encrypts" reversibly, bound to the name, and can be told to fail."""

    def __init__(self, machine: str = "this-pc") -> None:
        self.machine, self.fail_seal, self.sealed_names = machine, False, []

    def seal(self, name: str, value: str) -> bytes | None:
        if self.fail_seal:
            return None
        self.sealed_names.append(name)
        return base64.b64encode(f"{self.machine}|{name}|{value}".encode()[::-1])

    def open(self, name: str, sealed: bytes) -> str | None:
        try:
            machine, bound, value = base64.b64decode(sealed)[::-1].decode().split("|", 2)
        except (ValueError, UnicodeDecodeError):
            return None
        return value if (machine, bound) == (self.machine, name) else None


@pytest.fixture
def sealing(monkeypatch) -> FakeSealer:
    fake = FakeSealer()
    monkeypatch.setattr(keys, "sealer", lambda: fake)
    return fake


@pytest.fixture
def path(tmp_path: Path) -> Path:
    (tmp_path / "kiri").mkdir()
    return tmp_path / "kiri" / "keys.toml"


def on_disk(path: Path) -> bytes:
    return b"".join(f.read_bytes() for f in path.parent.rglob("*") if f.is_file())


def test_a_key_is_stored_sealed_and_never_in_the_clear(sealing, path: Path) -> None:
    where = save_key("venice", KEY, path)
    assert where == path.parent / "keys" / "venice.cred" and not path.exists()  # no plain file at all
    assert KEY.encode() not in on_disk(path)
    assert stat.S_IMODE(where.stat().st_mode) == 0o600 and stat.S_IMODE(where.parent.stat().st_mode) == 0o700
    assert read_key("venice", path) == KEY and has_key("venice", path) and is_sealed("venice", path)
    assert not list(where.parent.glob(".*tmp"))  # no half-written file left behind


def test_keys_are_separate_files_and_replacing_one_keeps_the_others(sealing, path: Path) -> None:
    save_key("venice", KEY, path)
    save_key("claude", OTHER, path)
    save_key("venice", OTHER + "x", path)
    assert read_key("venice", path) == OTHER + "x" and read_key("claude", path) == OTHER
    assert sorted(f.name for f in (path.parent / "keys").iterdir()) == ["claude.cred", "venice.cred"]


def test_a_sealed_key_opens_only_here_and_only_under_its_own_name(sealing, path: Path, monkeypatch) -> None:
    where = save_key("venice", KEY, path)
    shutil.copy(where, where.with_name("claude.cred"))  # the file renamed to another key
    with pytest.raises(BrainError) as info:
        read_key("claude", path)
    assert info.value.code == "bad_key_file" and KEY not in str(info.value)
    monkeypatch.setattr(keys, "sealer", lambda: FakeSealer("stolen-disk-in-another-pc"))
    with pytest.raises(BrainError) as info:
        read_key("venice", path)
    assert info.value.code == "bad_key_file" and "/brain key venice" in str(info.value)


def test_sealing_that_fails_stores_nothing_anywhere(sealing, path: Path) -> None:
    sealing.fail_seal = True
    with pytest.raises(BrainError) as info:
        save_key("venice", KEY, path)
    assert info.value.code == "seal_failed" and KEY not in str(info.value)
    assert not path.exists() and not (path.parent / "keys").exists()  # it did not fall back to the clear


def test_a_sealer_that_does_not_give_the_key_back_is_not_trusted(path: Path, monkeypatch) -> None:
    class Lossy(FakeSealer):
        def open(self, name, sealed):
            return "something-else-entirely"

    monkeypatch.setattr(keys, "sealer", lambda: Lossy())
    with pytest.raises(BrainError) as info:
        save_key("venice", KEY, path)
    assert info.value.code == "seal_failed" and not (path.parent / "keys").exists()


def test_a_damaged_or_foreign_sealed_file_is_an_error_not_a_key(sealing, path: Path) -> None:
    where = save_key("venice", KEY, path)
    where.write_bytes(b"not a sealed key")
    with pytest.raises(BrainError):
        read_key("venice", path)
    where.chmod(0o644)  # readable by others: refused before it is even opened
    with pytest.raises(BrainError) as info:
        read_key("venice", path)
    assert "only you can read" in str(info.value)
    assert has_key("venice", path) is False
    where.unlink()
    where.symlink_to(path.parent / "elsewhere")
    with pytest.raises(BrainError) as info:
        read_key("venice", path)
    assert info.value.code == "no_key"  # a link in its place is not followed: there is simply no key


@pytest.mark.parametrize("name", ["../venice", "a/b", "", "Venice", "x" * 40, ".", "venice.cred"])
def test_a_key_name_cannot_point_anywhere_else(sealing, path: Path, name: str) -> None:
    with pytest.raises(BrainError):
        save_key(name, KEY, path)
    with pytest.raises(BrainError):
        read_key(name, path)
    assert not (path.parent / "keys").exists()


def test_keys_in_the_plain_file_are_moved_into_sealed_storage(path: Path, monkeypatch) -> None:
    save_key("venice", KEY, path)  # a machine that could not seal (or an older Mr. Kiri): plain file
    save_key("claude", OTHER, path)
    assert KEY.encode() in on_disk(path) and not is_sealed("venice", path)
    fake = FakeSealer()
    monkeypatch.setattr(keys, "sealer", lambda: fake)
    assert sorted(migrate(path)) == ["claude", "venice"]
    assert not path.exists()  # the plain file is gone with its last key
    assert KEY.encode() not in on_disk(path) and OTHER.encode() not in on_disk(path)
    assert read_key("venice", path) == KEY and read_key("claude", path) == OTHER and is_sealed("claude", path)
    assert migrate(path) == []  # nothing left to move


def test_a_key_that_cannot_be_sealed_stays_where_it_is(path: Path, monkeypatch) -> None:
    save_key("venice", KEY, path)
    fake = FakeSealer()
    fake.fail_seal = True
    monkeypatch.setattr(keys, "sealer", lambda: fake)
    assert migrate(path) == []
    assert read_key("venice", path) == KEY and path.exists()  # still usable, still in the plain file


def test_without_sealing_the_plain_file_is_used_and_said_to_be_plain(path: Path) -> None:
    assert save_key("venice", KEY, path) == path
    assert read_key("venice", path) == KEY and not is_sealed("venice", path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 and migrate(path) == []


def test_storing_a_key_sealed_takes_its_old_plain_copy_away(path: Path, monkeypatch) -> None:
    save_key("venice", KEY, path)
    save_key("claude", OTHER, path)
    monkeypatch.setattr(keys, "sealer", lambda: FakeSealer())
    save_key("venice", KEY + "new", path)
    assert KEY.encode() not in path.read_bytes() and OTHER.encode() in path.read_bytes()  # only that key left the file
    assert read_key("venice", path) == KEY + "new" and read_key("claude", path) == OTHER


@pytest.mark.skipif(shutil.which("systemd-creds", path="/usr/bin:/bin") is None, reason="needs systemd-creds")
def test_the_real_sealer_round_trips_and_binds_the_name(tmp_path: Path) -> None:
    real = keys.SystemdSealer(shutil.which("systemd-creds", path="/usr/bin:/bin"))
    sealed = real.seal("probe", KEY)
    if sealed is None:
        pytest.skip("this system cannot seal for a user (no TPM or host key reachable)")
    assert KEY.encode() not in sealed and len(sealed) > 100
    assert real.open("probe", sealed) == KEY
    assert real.open("other", sealed) is None  # the same file under another name does not open
    assert real.open("probe", sealed[:-20] + b"A" * 20) is None  # tampered with: does not open
