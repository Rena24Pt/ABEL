"""Private data and synthetic delivery. Only the fixture owner approves a packet."""

import json
import os
import subprocess
from dataclasses import replace

import pytest
from pydantic import ValidationError

from abel_core import run_storage
from abel_core.desk_store import DeskError
from abel_core.run_delivery import Acknowledgement
from abel_core.run_storage import sha
from phase_c_lab import ALL, REVIEWER, VERIFIER, WORKER, git, pilot, receiver  # noqa: F401
from test_runs import cancel, refused


def test_exact_report_after_source_edit_and_restart(pilot):
    p = pilot
    original = p.report.read_bytes()
    m = p.capture(recipients=(WORKER,), revision=p.base)
    p.report.write_text("changed\n")
    assert p.d.preview(p.run, m["id"]) == original
    selection = p.packet_for(m)
    effect = p.approve(selection)
    p.restart()
    calls = []
    p.d.deliver(effect, WORKER, receiver(WORKER, calls))
    assert calls[0][1] == {"report/report.txt": original}
    assert calls[0][0]["read_only"][0]["sha256"] == sha(original)
    with refused("not_pending"):
        p.d.deliver(effect, WORKER, pytest.fail)


@pytest.mark.parametrize("role", ALL)
def test_exact_tree(pilot, role):
    p = pilot
    (p.top / "source").write_bytes(b"staged\n")
    git(p.top, "add", "source")
    data = b"live text\n"
    (p.top / "source").write_bytes(data)
    m = p.d.snapshot(p.run, ("source",), recipients=(role,))
    selection = p.packet_for(m, role, "work", "source")
    calls = []
    p.d.deliver(p.approve(selection), role, receiver(role, calls))
    assert calls[0][1] == {"work/source": data}


def test_quota_includes_orphans_and_missing_references(pilot):
    p = pilot
    m = p.capture()
    path = p.d._vault(p.run).path
    assert path.stat().st_mode & 0o777 == 0o700
    assert (path / m["id"]).stat().st_mode & 0o777 == 0o600
    assert not p.d.policy.is_readable(path)
    alias = p.home / "alias"
    alias.symlink_to(path)
    assert not p.d.policy.is_readable(alias)
    (path / m["id"]).rename(path / "orphan")
    p.restart(quota=m["size"] * 3 - 1)
    with refused("quota"):
        p.capture()
    inv = p.d.inventory(p.run)
    assert inv["orphans"] == {"orphan": m["size"]}
    assert inv["artifacts"][m["id"]]["status"] == "missing"
    assert inv["artifacts"][m["id"]]["pinned"]


@pytest.mark.parametrize("damage", ["missing", "corrupt", "permissions", "hardlink", "symlink"])
def test_damage_before_dispatch_is_terminal(pilot, damage):
    p = pilot
    m = p.capture(recipients=(WORKER,))
    effect = p.approve(p.packet_for(m))
    file = p.d._vault(p.run).path / m["id"]
    if damage in ("missing", "symlink"):
        file.rename(p.home / "saved")
        if damage == "symlink":
            file.symlink_to(p.home / "saved")
    elif damage == "permissions":
        file.chmod(0o644)
    elif damage == "hardlink":
        os.link(file, p.home / "extra")
    else:
        file.write_bytes(b"bad")
    p.restart()
    reason = "missing" if damage == "missing" else "corrupt"
    with refused(reason):
        p.d.deliver(effect, WORKER, pytest.fail)
    inv = p.d.inventory(p.run)
    assert inv["artifacts"][m["id"]]["status"] == reason
    assert inv["deliveries"][0]["state"] == "held"


@pytest.mark.parametrize("problem", ["symlink", "parent_link", "hardlink", "traversal", "fifo", "archive",
                                     "zip", "wrong_uid", "mount", "private", "changed", "replaced"])
def test_report_guards(pilot, problem, monkeypatch):
    p = pilot
    f = p.report
    checksum = sha(f.read_bytes())
    name = f.name
    if problem == "symlink":
        (f.parent / "other.md").symlink_to(f)
        name = "other.md"
    if problem == "parent_link":
        (f.parent / "sub").symlink_to(f.parent)
        name = "sub/" + name
    if problem == "hardlink":
        os.link(f, f.parent / "extra")
    if problem == "traversal":
        name = "../inputs/note.md"
    if problem == "fifo":
        name = "pipe.md"
        os.mkfifo(f.parent / name)
    if problem == "archive":
        name = "unsafe.zip"
    if problem == "zip":
        f.write_bytes(b"PK\x03\x04../")
        checksum = sha(f.read_bytes())
    if problem == "wrong_uid":
        monkeypatch.setattr(run_storage.os, "getuid", lambda: -1)
    if problem == "mount":
        original = run_storage._mount
        monkeypatch.setattr(run_storage, "_mount",
                            lambda fd: -1 if os.readlink(f"/proc/self/fd/{fd}") == str(f) else original(fd))
    if problem == "private":
        name = ".env.txt"
    if problem == "changed":
        f.write_bytes(b"new")
    if problem == "replaced":
        def replace_file(point):
            if point == "staged":
                f.rename(f.parent / "saved")
                f.write_bytes((f.parent / "saved").read_bytes())
        p.d.checkpoint = replace_file
    with pytest.raises(DeskError):
        p.d.report(p.run, name, checksum)
    if problem == "wrong_uid":
        with pytest.raises(DeskError):
            run_storage.read(f)
        return
    assert p.d.inventory(p.run)["artifacts"] == {}


def test_lineage_and_unknown_default(pilot):
    p = pilot
    m = p.capture()
    assert m["sensitivity"] == "local-only" and m["validation"] == "background"
    derived = p.capture(recipients=(WORKER,), parents=(m["id"],))
    assert derived["parents"].keys() == {m["id"]}
    assert not derived["recipients"]
    with refused("not_shared"):
        p.approve(p.packet_for(derived))
    p.report.write_text("password = sample12345")
    denied = p.capture(recipients=(WORKER,))
    assert denied["sensitivity"] == "denied"
    with refused("denied"):
        p.d.preview(p.run, denied["id"])
    p.report.write_text("clean extract")
    assert p.capture(recipients=(WORKER,), parents=(denied["id"],))["sensitivity"] == "denied"


def test_revalidate_every_parent_and_policy(pilot):
    p = pilot
    original = p.capture(recipients=(WORKER,))
    p.report = p.report.with_name("another.md")
    p.report.write_text("explicit extract")
    derived = p.capture(recipients=(WORKER,), parents=(original["id"],))
    effect = p.approve(p.packet_for(derived))
    p.policy = replace(p.policy, local_only_paths=(p.home / "inputs" / "note.md",))
    p.restart()
    with refused("denied"):
        p.d.deliver(effect, WORKER, pytest.fail)
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "held"


def test_local_only_beats_explicit_recipients(pilot):
    p = pilot
    p.policy = replace(p.policy, local_only_paths=(p.report.parent,))
    p.restart()
    m = p.capture(recipients=(WORKER,))
    assert m["sensitivity"] == "local-only" and not m["recipients"]
    assert p.d.preview(p.run, m["id"]) == p.report.read_bytes()


@pytest.mark.parametrize("role", [REVIEWER, VERIFIER])
def test_no_report_to_review_or_verification(pilot, role):
    p = pilot
    m = p.capture(recipients=(role,))
    with refused("wrong_role"):
        p.approve(p.packet_for(m, role))


def test_preview_and_encoded_budget_are_independent(pilot):
    p = pilot
    p.report.write_bytes(b"\\," * 33000)
    target = WORKER.model_copy(update={"budget": 70000})
    m = p.capture(recipients=(target,))
    with refused("preview_limit"):
        p.d.preview(p.run, m["id"])
    with refused("packet_refused"):
        p.approve(p.packet_for(m, target))
    p.report.write_bytes(b"a" * (run_storage.BRIEF + 1))
    with refused("too_large"):
        p.capture()


@pytest.mark.parametrize("problem", ["identity", "destination", "channel", "role", "unavailable", "lease"])
def test_refuse_before_call(pilot, problem):
    p = pilot
    selection = p.packet_for(p.capture(recipients=(WORKER,)))
    effect = p.approve(selection)
    target = WORKER
    if problem == "lease":
        p.now = selection.expires
    elif problem != "unavailable":
        target = WORKER.model_copy(update={problem: dict(channel="structured", role="reviewer").get(problem, "other")})
    with pytest.raises(DeskError):
        p.d.deliver(effect, target, None if problem == "unavailable" else pytest.fail)
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "held"


def test_no_grant_replay_or_unsupported_route(pilot):
    p = pilot
    selection = p.packet_for(p.capture(recipients=(WORKER,)))
    _, shown = p.d.proposal(p.run, selection)
    changed = selection.model_copy(update={"expires": selection.expires - 1})
    with refused("stale_preview"):
        p.d.approve(p.run, changed, shown)
    with pytest.raises(ValidationError):
        p.d.proposal(p.run, selection.model_copy(update={"recipient": WORKER.model_copy(update={"channel": "argv"})}))
    effect = p.approve(selection)
    assert effect == p.approve(selection)
    p.restart(grants=set())
    with refused("not_pending"):
        p.d.deliver(effect, WORKER, pytest.fail)
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "withdrawn"


@pytest.mark.parametrize("fault", ["claim", "wrong_packet", "lost", "wrong_recipient"])
def test_completion_is_not_a_receipt(pilot, fault):
    p = pilot
    selection = p.packet_for(p.capture(recipients=(WORKER,)))
    effect = p.approve(selection)
    calls = []

    def actor(tag, packet, brief, read):
        calls.append(tag)
        if fault != "claim":
            read("report/report.txt")
        if fault == "lost":
            raise RuntimeError("private diagnostic")
        return Acknowledgement(effect=tag, packet="other" if fault == "wrong_packet" else packet,
                               recipient=VERIFIER if fault == "wrong_recipient" else WORKER)
    with refused("submission_uncertain"):
        p.d.deliver(effect, WORKER, actor)
    p.restart()
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "uncertain"
    with refused("not_pending"):
        p.d.deliver(effect, WORKER, actor)
    assert calls == [effect]


@pytest.mark.parametrize("during", [False, True])
def test_cancellation_and_retention(pilot, during):
    p = pilot
    selection = p.packet_for(p.capture(recipients=(WORKER,)))
    effect = p.approve(selection)
    if during:
        def actor(tag, packet, brief, take):
            take("report/report.txt")
            cancel(p.d, p.run)
            return Acknowledgement(effect=tag, packet=packet, recipient=WORKER)
        p.d.deliver(effect, WORKER, actor)
    else:
        cancel(p.d, p.run)
        with refused("not_pending"):
            p.d.deliver(effect, WORKER, pytest.fail)
    p.restart()
    assert p.d.inspect(p.run)["phase"] == "cancelled"
    inv = p.d.inventory(p.run)
    assert inv["deliveries"][0]["state"] == ("received" if during else "withdrawn")
    assert all(v["expired"] and v["pinned"] for v in inv["artifacts"].values())
    assert inv["review"]["temporary"] == p.now + 7 * 86400000
    assert inv["review"]["evidence"] == p.now + 30 * 86400000


def test_only_named_reads_no_content_in_process_or_audit(pilot, monkeypatch, capsys, caplog):
    p = pilot
    p.report.write_bytes("special\tð\r\nquote\"".encode())
    data = p.report.read_bytes()
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("unexpected process"))
    m = p.capture(recipients=(WORKER,))
    selection = p.packet_for(m)
    effect = p.approve(selection)
    retained = []

    def guest(tag, packet, brief, read):
        retained.append(read)
        assert set(json.loads(brief)) == {"task", "constraints", "checks", "missing", "read_only",
                                          "output", "instructions"}
        assert read("report/report.txt") == data
        for path in ("../", "AGENTS.md", ".git/config", m["id"]):
            with refused("unavailable"):
                read(path)
        return Acknowledgement(effect=tag, packet=packet, recipient=WORKER)

    p.d.deliver(effect, WORKER, guest)
    with refused("unavailable"):
        retained[0]("report/report.txt")
    assert b"special" not in p.d.audit.path.read_bytes() + p.d.path.read_bytes()
    assert "special" not in str(capsys.readouterr()) + caplog.text
    assert p.d.inspect(p.run)["phase"] == "collecting"



@pytest.mark.parametrize("reason", ["expired", "revoked"])
def test_scoped_read_revoked_during_delivery(pilot, reason):
    p = pilot
    selection = p.packet_for(p.capture(recipients=(WORKER,)))
    effect = p.approve(selection)

    def delayed(tag, packet, brief, take):
        if reason == "expired":
            p.now = selection.expires
        else:
            cancel(p.d, p.run)
        with refused(reason):
            take("report/report.txt")
        return Acknowledgement(effect=tag, packet=packet, recipient=WORKER)

    with refused("submission_uncertain"):
        p.d.deliver(effect, WORKER, delayed)
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "uncertain"


def test_revalidate_after_dispatch_audit(pilot):
    p = pilot
    m = p.capture(recipients=(WORKER,))
    effect = p.approve(p.packet_for(m))

    def tamper(point):
        if point == "dispatch_audited":
            (p.d._vault(p.run).path / m["id"]).write_bytes(b"changed")
    p.d.checkpoint = tamper
    with refused("corrupt"):
        p.d.deliver(effect, WORKER, pytest.fail)
    assert p.d.inventory(p.run)["deliveries"][0]["state"] == "held"


def test_missing_parent_invalidates_dependent(pilot):
    p = pilot
    m = p.capture(recipients=(WORKER,))
    derived = p.capture(parents=(m["id"],), recipients=(WORKER,))
    assert derived["parent_digests"] == [m["sha256"]]
    effect = p.approve(p.packet_for(derived))
    (p.d._vault(p.run).path / m["id"]).rename(p.home / "removed")
    with refused("missing"):
        p.d.deliver(effect, WORKER, pytest.fail)
    assert p.d.inventory(p.run)["artifacts"][derived["id"]]["status"] == "invalid_parent"


def test_exclusive_staging_fault_preserves_bytes(pilot, monkeypatch):
    p = pilot
    original = run_storage.Vault.stage

    def occupied(vault, key, data, checkpoint):
        vault.path.mkdir(parents=True, mode=0o700)
        vault.path.parent.chmod(0o700)
        (vault.path / key).write_bytes(b"collision")
        original(vault, key, data, checkpoint)

    monkeypatch.setattr(run_storage.Vault, "stage", occupied)
    with refused("unavailable"):
        p.capture()
    inv = p.d.inventory(p.run)
    assert not inv["artifacts"] and list(inv["orphans"].values()) == [len(b"collision")]


def test_restart_revokes_pending_lease(pilot):
    p = pilot
    selection = p.packet_for(p.capture(recipients=(WORKER,)))
    effect = p.approve(selection)
    p.now = selection.expires
    p.restart()
    with refused("not_pending"):
        p.d.deliver(effect, WORKER, pytest.fail)
    assert p.d.inventory(p.run)["deliveries"][0]["reason"] == "expired"


def test_reentrant_dispatch_cannot_fork(pilot):
    p = pilot
    selection = p.packet_for(p.capture(recipients=(WORKER,)))
    effect = p.approve(selection)
    calls = []

    def actor(*args):
        with refused("not_pending"):
            p.d.deliver(effect, WORKER, pytest.fail)
        return receiver(WORKER, calls)(*args)

    p.d.deliver(effect, WORKER, actor)
    assert len(calls) == 1
