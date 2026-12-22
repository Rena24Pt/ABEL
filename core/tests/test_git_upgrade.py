"""Only disposable repositories, synthetic kernel replies and private XDG state."""
import hashlib
import json
import os
import stat
import struct
from types import SimpleNamespace

import pytest

from abel_core import audit, git_identity, git_upgrade, gitbox
from abel_core.desk_store import DeskStore
from test_worktrees import git, repo  # noqa: F401


@pytest.fixture
def covered(repo, monkeypatch):
    store = DeskStore(git_upgrade.directory().parent / "desk.db")
    store.add_project(str(repo), "Synthetic")
    git_upgrade.inventory(store)
    monkeypatch.setattr("builtins.input", lambda _: "yes")
    return gitbox.layout(repo)


@pytest.fixture
def approved(covered, btrfs_identity):
    assert git_upgrade.review(covered.top) == 0
    return git_upgrade.receipt(covered)


def test_device_change_and_linked_checkout(covered, btrfs_identity, monkeypatch, tmp_path):
    at = covered
    info = at.common.stat()
    legacy = f"{info.st_dev}:{info.st_ino}:{at.common}"
    marker = git_upgrade.directory() / hashlib.sha256(os.fsencode(legacy)).hexdigest()
    marker.touch(mode=0o600)
    before = marker.stat()
    with pytest.raises(gitbox.Unsafe, match="Legacy"):
        git_upgrade.check(at)
    linked = tmp_path / "linked"
    git(at.top, "worktree", "add", "-qb", "linked", str(linked))
    assert git_upgrade.review(linked) == 0
    path = git_upgrade.receipt(at)
    raw = path.read_bytes()
    assert json.loads(raw) == dict(version=1, key=path.name, inode=info.st_ino, **btrfs_identity)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert before == marker.stat() and not marker.read_bytes()
    git(at.top, "config", "user.name", "updated")
    (at.common / "new-entry").touch()

    def renumber(call):
        def changed(*args, **kwargs):
            result = call(*args, **kwargs)
            if os.path.samestat(result, info):
                values = list(result)
                values[stat.ST_DEV] += 1
                return os.stat_result(values)
            return result
        return changed

    for fn in ("stat", "lstat", "fstat"):
        monkeypatch.setattr(os, fn, renumber(getattr(os, fn)))
    assert at.common.stat().st_dev != info.st_dev
    for folder in (at.top, linked):
        git_upgrade.check(gitbox.layout(folder))
    assert path.read_bytes() == raw


@pytest.mark.parametrize("key", ["fs_uuid", "subvol_uuid", "tree_id", "birth_ns"])
def test_snapshot_or_reused_inode(approved, covered, btrfs_identity, key):
    old = approved.read_bytes()
    btrfs_identity[key] = "56" * 16 if key.endswith("uuid") else btrfs_identity[key] + 1
    with pytest.raises(gitbox.Unsafe, match="identity changed"):
        git_upgrade.check(covered)
    assert approved.read_bytes() == old
    assert git_upgrade.review(covered.top) == 0
    git_upgrade.check(covered)
    assert approved.read_bytes() != old


@pytest.mark.parametrize("field,value", [
    ("birth_ns", None), ("extra", 1), ("inode", "999"),
    ("version", True), ("filesystem", "ext4"), ("filesystem", "BTRFS"),
    ("tree_id", True), ("tree_id", 5.0), ("tree_id", 0), ("tree_id", 255), ("tree_id", 2**64),
    ("inode", False), ("inode", 256.0), ("inode", 255), ("inode", 2**64),
    ("birth_ns", True), ("birth_ns", 1e9), ("birth_ns", 999_999_999), ("birth_ns", 2**63 * 10**9),
    *((key, bad) for key in ("fs_uuid", "subvol_uuid")
      for bad in (123, "0" * 32, "a" * 31, "a" * 33, "A" * 32, "g" * 32, "ab " * 10 + "ab")),
])
def test_malformed_v1_preserved_without_prompt(approved, covered, monkeypatch, capsys, field, value):
    record = json.loads(approved.read_bytes())
    if value is None:
        del record[field]
    else:
        record[field] = value
    raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    approved.write_bytes(raw)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("prompted for malformed receipt"))
    assert git_upgrade.review(covered.top) == 1
    assert approved.read_bytes() == raw
    assert "Invalid or unsupported Git approval" in capsys.readouterr().out
    with pytest.raises(gitbox.Unsafe, match="Invalid or unsupported Git approval"):
        git_upgrade.check(covered)
    assert approved.read_bytes() == raw


@pytest.mark.parametrize("tree,inode,birth", [
    (5, 256, 10**9), (256, 2**64 - 1, 2**63 * 10**9 - 1), (2**64 - 1, 257, 10**9 + 1),
])
def test_valid_v1_limits_allow_explicit_reapproval(approved, covered, monkeypatch, tree, inode, birth):
    record = json.loads(approved.read_bytes())
    record.update(tree_id=tree, inode=inode, birth_ns=birth, fs_uuid="0" * 31 + "a")
    raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
    approved.write_bytes(raw)
    with pytest.raises(gitbox.Unsafe, match="identity changed"):
        git_upgrade.check(covered)
    with monkeypatch.context() as patch:
        patch.setattr("builtins.input", lambda _: "no")
        assert git_upgrade.review(covered.top) == 1
    assert approved.read_bytes() == raw
    assert git_upgrade.review(covered.top) == 0
    git_upgrade.check(covered)


def test_replacement_at_same_path(approved, covered):
    covered.common.rename(covered.top / "original")
    git(covered.top, "init", "-q")
    with pytest.raises(gitbox.Unsafe, match="replacement"):
        git_upgrade.check(gitbox.layout(covered.top))


def test_identity_unavailable_after_approval(approved, covered, monkeypatch, capsys):
    old = approved.read_bytes()

    def unsupported(fd):
        raise gitbox.Unsafe("Cannot verify Btrfs.")

    monkeypatch.setattr(git_identity, "_probe", unsupported)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unverifiable identity"))
    with pytest.raises(gitbox.Unsafe, match="Btrfs"):
        git_upgrade.check(covered)
    assert git_upgrade.review(covered.top) == 1
    assert "Cannot verify Btrfs" in capsys.readouterr().out
    assert approved.read_bytes() == old


def test_subvolume_changed_during_prompt(covered, btrfs_identity, monkeypatch):
    def snapshot(_):
        btrfs_identity["subvol_uuid"] = "ab" * 16
        return "yes"

    monkeypatch.setattr("builtins.input", snapshot)
    assert git_upgrade.review(covered.top) == 1
    assert not git_upgrade.receipt(covered).exists()


@pytest.mark.parametrize("data", [b"{}", b"null", b'["relative"]', b'["/path/../other"]', b'["/a\\u0000"]'])
def test_bad_inventory_blocks_check_and_review(approved, covered, data):
    (approved.parent / "previous").write_bytes(data)
    with pytest.raises(gitbox.Unsafe, match="inventory"):
        git_upgrade.check(covered)
    assert git_upgrade.review(covered.top) == 1


def test_competing_review_and_swap_at_confirmation(covered, btrfs_identity, monkeypatch, capsys):
    def swap(_):
        assert git_upgrade.review(covered.top) == 1
        covered.common.rename(covered.top / "original")
        git(covered.top, "init", "-q", "-b", "main")
        return "yes"

    monkeypatch.setattr("builtins.input", swap)
    assert git_upgrade.review(covered.top) == 1
    report = capsys.readouterr().out
    assert "Another Git review" in report and "changed" in report
    assert not git_upgrade.receipt(covered).exists()


@pytest.mark.parametrize("kind", ["empty", "large", "duplicate", "version", "float", "wrong_key",
                                  "link", "hardlink", "mode", "fifo", "root_link", "root_mode"])
def test_untrusted_record(approved, covered, kind):
    path = approved
    data = path.read_bytes()
    if kind == "empty":
        path.write_bytes(b"")
    elif kind == "large":
        path.write_bytes(b"x" * 4097)
    elif kind == "duplicate":
        path.write_bytes(b'{"version":1,' + data[1:])
    elif kind in ("float", "version"):
        path.write_bytes(data.replace(b'"version":1', b'"version":1.0' if kind == "float" else b'"version":2'))
    elif kind == "wrong_key":
        path.write_bytes(data.replace(path.name.encode(), b"other"))
    elif kind in ("link", "root_link"):
        target = path if kind == "link" else path.parent
        target.symlink_to(target.rename(target.with_name("original")))
    elif kind == "hardlink":
        os.link(path, path.with_name("copy"))
    elif kind == "mode":
        path.chmod(0o644)
    elif kind == "root_mode":
        path.parent.chmod(0o755)
    elif kind == "fifo":
        path.rename(path.with_name("old"))
        os.mkfifo(path)
    with pytest.raises(gitbox.Unsafe):
        git_upgrade.check(covered)
    assert git_upgrade.review(covered.top) == 1


@pytest.mark.parametrize("failure", ["fsync", "replace", "audit"])
def test_failed_update_preserves_previous(approved, covered, btrfs_identity, monkeypatch, failure):
    old = approved.read_bytes()
    btrfs_identity["birth_ns"] += 1

    def fail(*args, **kwargs):
        if failure == "audit":
            raise audit.AuditError("sensitive")
        raise OSError("sensitive")

    with monkeypatch.context() as patch:
        if failure == "audit":
            patch.setattr(audit.AuditLog, "log", fail)
            with pytest.raises(gitbox.Unsafe, match="audit"):
                git_upgrade.check(covered)
        else:
            patch.setattr(os, failure, fail)
        assert git_upgrade.review(covered.top) == 1
    assert approved.read_bytes() == old
    assert not list(approved.parent.glob(".pending-*"))
    with pytest.raises(gitbox.Unsafe, match="identity changed"):
        git_upgrade.check(covered)


def test_directory_sync_failure_reports_uncertain_install(covered, btrfs_identity, monkeypatch, capsys):
    calls = []

    def sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            calls.append("directory")
            raise OSError()
        calls.append("file")

    monkeypatch.setattr(os, "fsync", sync)
    assert git_upgrade.review(covered.top) == 1
    assert calls == ["file", "directory"]
    assert "durability is uncertain" in capsys.readouterr().out
    assert git_upgrade.receipt(covered).exists()


def test_audit_has_no_content(covered, btrfs_identity, monkeypatch):
    git(covered.top, "config", "user.name", "private")
    with pytest.raises(gitbox.Unsafe):
        git_upgrade.check(covered)
    with monkeypatch.context() as patch:
        patch.setattr("builtins.input", lambda _: "y")
        assert git_upgrade.review(covered.top) == 1
    assert git_upgrade.review(covered.top) == 0
    git_upgrade.check(covered)
    btrfs_identity["tree_id"] += 1
    with pytest.raises(gitbox.Unsafe):
        git_upgrade.check(covered)
    events = list(audit.AuditLog().read())
    assert [e["outcome"] for e in events] == ["review_required", "declined", "confirmed", "verified", "identity_mismatch"]
    for event in events:
        assert set(event) == {"ts", "event", "version", "outcome"}
        assert event["event"] == "git_review" and event["version"] == 1


def test_other_projects_do_not_need_filesystem_support(covered, tmp_path, monkeypatch):
    other = tmp_path / "unrelated"
    git(other, "init")
    monkeypatch.setattr(git_identity, "_probe", lambda _: pytest.fail("unnecessary probe"))
    git_upgrade.check(gitbox.layout(other))


@pytest.fixture
def kernel(monkeypatch):
    # Independent Linux x86-64 ABI fixtures. No mounted test image or root needed.
    state = SimpleNamespace(magic=0x9123683E, mask=0x8900, inode=999, sec=123, ns=456,
                            tree=300, subvol=300, fsid=b"F" * 16, uuid=b"U" * 16, error=None)

    def statfs(fd, buf):
        struct.pack_into("=q", buf, 0, state.magic)
        return 0

    def statx(fd, path, flags, mask, buf):
        assert (fd, path, flags, mask) == (42, b"", 0x1000, 0x8900)
        struct.pack_into("=I", buf, 0, state.mask)
        struct.pack_into("=Q", buf, 32, state.inode)
        struct.pack_into("=qI", buf, 80, state.sec, state.ns)
        struct.pack_into("=Q", buf, 160, state.tree)
        return -1 if state.error == "statx" else 0

    def ioctl(fd, request, buf):
        assert fd == 42
        if state.error == "ioctl":
            raise PermissionError()
        data = bytearray(buf)
        if request == 0x8400941F:
            assert len(buf) == 1024
            data[16:32] = state.fsid
        else:
            assert request == 0x81F8943C and len(buf) == 504
            struct.pack_into("=Q", data, 0, state.subvol)
            data[296:312] = state.uuid
        return bytes(data)

    monkeypatch.setattr(git_identity.ctypes, "CDLL", lambda _: SimpleNamespace(fstatfs=statfs, statx=statx))
    monkeypatch.setattr(git_identity.fcntl, "ioctl", ioctl)
    original = os.fstat
    monkeypatch.setattr(os, "fstat", lambda fd: SimpleNamespace(st_ino=999) if fd == 42 else original(fd))
    return state


def test_kernel_fields(kernel):
    assert git_identity._probe(42) == dict(filesystem="btrfs", inode=999, birth_ns=123000000456,
                                          tree_id=300, fs_uuid="46" * 16, subvol_uuid="55" * 16)


@pytest.mark.parametrize("field,value", [
    ("magic", 0xEF53), ("mask", 0x900), ("mask", 0x8100), ("mask", 0x8800), ("inode", 998),
    ("sec", 0), ("ns", 10**9), ("subvol", 301), ("fsid", bytes(16)), ("uuid", bytes(16)),
    ("error", "statx"), ("error", "ioctl"),
])
def test_unverifiable_kernel_fields(kernel, field, value):
    setattr(kernel, field, value)
    with pytest.raises(gitbox.Unsafe, match="Btrfs"):
        git_identity._probe(42)
