"""Interrupt the real SQLite writer and file descriptors, including after recipient consumption."""

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from abel_core.permissions import Policy
from abel_core.run_artifacts import ArtifactRuns
from abel_core.run_delivery import Acknowledgement
from abel_core.run_resources import DAY
from adapter_lab import Lab
from phase_c_lab import Pilot, WORKER, receiver
from test_git_isolation import saved
from test_runs import observe, refused, send


PROTECTION = ("pins", "protected_uncommitted", "protected", "protection_audited")
CAPTURE = ("capture_started_uncommitted", "capture_started", "capture_intent", "collected",
           "exclusive", "written", "file_synced", "directory_synced", "staged", "rechecked",
           "manifest_uncommitted", "manifest", "manifest_audited")
DELIVERY = ("approved_uncommitted", "approved", "approval_audited", "verified", "sending_uncommitted",
            "sending", "dispatch_audited", "external", "consumed", "receipt_uncommitted",
            "receipt", "receipt_audited")


def child(path, fault, run, grant, base):
    def checkpoint(stage):
        if stage == fault:
            os._exit(77)

    def fake(effect, packet, brief, take):
        assert take("report/report.txt")
        with (path / "counter").open("xb") as f:
            f.write(effect.encode())
            f.flush()
            os.fsync(f.fileno())
        checkpoint("external")
        return Acknowledgement(effect=effect, packet=packet, recipient=WORKER)

    from adapter_lab import adapter
    from abel_core.run_evidence import Cutover, CONSUMERS
    # Reopen through the regular takeover path, without recreating a fixture.
    p = Pilot.__new__(Pilot)
    p.path, p.home = path / "desk", path
    p.report = path / "inputs" / "note.md"
    p.run, p.now = run, DAY + 100
    p.policy = Policy.default(path)
    p.routes = (adapter(),)
    p.cutover = Cutover(boundary=DAY, joined=CONSUMERS, legacy_stopped=True, outstanding=0)
    with p.open(grants={grant}, checkpoint=checkpoint) as d:
        if fault in PROTECTION:
            d.protect(run, base)
        elif fault in CAPTURE:
            d.snapshot(run, ("source",), recipients=(WORKER,))
        else:
            report = p.capture(recipients=(WORKER,))
            effect = p.approve(p.packet_for(report))
            d.deliver(effect, WORKER, fake)


@pytest.mark.parametrize("fault", (*PROTECTION, *CAPTURE, *DELIVERY))
def test_death(tmp_path, fault):
    p = Pilot(tmp_path, start=fault not in PROTECTION)
    p.d.close()
    before = saved(p.repo)
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).parent))
    result = subprocess.run([sys.executable, "-c",
                             "from pathlib import Path; import sys; from test_phase_c_recovery import child; "
                             "child(Path.cwd(), *sys.argv[1:])", fault, p.run, p.grant, p.base],
                            env=env, cwd=tmp_path, timeout=15)
    assert result.returncode == 77
    calls = len(p.calls)
    with p.open(grants={p.grant}) as d:
        inv = d.inventory(p.run)
        assert len(p.calls) == calls
        d.flush(p.run)
        assert not d.inspect(p.run)["audit_pending"]
        assert saved(p.repo) == before
        if fault in PROTECTION:
            if PROTECTION.index(fault) < PROTECTION.index("protected"):
                assert inv["protection"] == "quarantine"
                with refused("quarantine"):
                    send(d, p.run)
            else:
                assert inv["protection"] != "quarantine"
                with refused("quarantine"):
                    d.protect(p.run, p.base)
        elif fault in CAPTURE:
            index = CAPTURE.index(fault)
            assert bool(inv["orphans"]) == (CAPTURE.index("exclusive") <= index < CAPTURE.index("manifest"))
            assert bool(inv["artifacts"]) == (index >= CAPTURE.index("manifest"))
            if inv["artifacts"]:
                item, = inv["artifacts"].values()
                assert item["status"] == "captured"
        else:
            m, = inv["artifacts"].values()
            selection = p.packet_for(m["manifest"])
            if fault == "approved_uncommitted":
                assert not inv["deliveries"]
            else:
                row, = inv["deliveries"]
                after_send = DELIVERY.index(fault) >= DELIVERY.index("sending")
                received = DELIVERY.index(fault) >= DELIVERY.index("receipt")
                assert row["state"] == ("received" if received else "uncertain" if after_send else "pending")
                if after_send:
                    with refused("not_pending"):
                        d.deliver(row["id"], WORKER, pytest.fail)
                else:
                    assert p.approve(selection) == row["id"]
                    calls = []
                    d.deliver(row["id"], WORKER, receiver(WORKER, calls))
                    assert len(calls) == 1
        counter = tmp_path / "counter"
        if fault in DELIVERY[DELIVERY.index("external"):]:
            assert counter.read_text() == row["id"]
        else:
            assert not counter.exists()
        assert saved(p.repo) == before
        with sqlite3.connect(d.path) as db:
            assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
            assert not db.execute("PRAGMA foreign_key_check").fetchall()


def test_preserve_phase_b_ready_fixture_and_verified_backup(tmp_path):
    p = Lab(tmp_path / "desk")
    t = p.turn()
    p.emit(t, 1, "executing")
    p.emit(t, 2, "completed")
    p.d.exited(t, p.target(t), 0)
    observe(p.d, t, "writers_gone", p.target(t))
    before = p.d.inspect(t.run)
    p.d.close()
    with ArtifactRuns(p.path, lambda: p.now, pytest.fail, adapters=p.routes, cutover=p.cutover,
                      grants={before["grant_digest"]}, policy=Policy.default(tmp_path)) as d:
        assert d.inspect(t.run) == before
        (tmp_path / "inputs").mkdir()
        note = tmp_path / "inputs" / "report.txt"
        note.write_text("external report")
        from abel_core.run_storage import sha
        assert d.report(t.run, note.name, sha(note.read_bytes()))["attempt"] == 1
    backup, = p.path.glob("desk.db.before-v4-*.bak")
    with sqlite3.connect(backup) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT id,phase FROM runs").fetchone() == (t.run, "collecting")


@pytest.mark.parametrize("kind", ["phase_a", "active_phase_b"])
def test_wrong_or_active_fixture_keeps_original_reader(tmp_path, kind):
    from abel_core.runs import Runs
    from test_runs import create

    p = Lab(tmp_path / "desk")
    p.d.close()
    if kind == "phase_a":
        with Runs(p.path, lambda: p.now, pytest.fail) as desk:
            run = desk.request(create())["run"]
    else:
        with p.open() as desk:
            run = p.start()
    with refused("wrong_fixture" if kind == "phase_a" else "finish_phase_b"):
        ArtifactRuns(p.path, lambda: p.now, pytest.fail, adapters=p.routes, cutover=p.cutover,
                     policy=Policy.default(tmp_path))
    with sqlite3.connect(p.path / "desk.db") as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert db.execute("SELECT id FROM runs").fetchone()[0] == run
    with (Runs(p.path, lambda: p.now, pytest.fail) if kind == "phase_a" else p.open()) as desk:
        assert desk.inspect(run)["id"] == run


def test_revoke_after_exit_before_writer_proof(tmp_path):
    p = Pilot(tmp_path, start=False)
    p.d.protect(p.run, p.base)
    turn = p.finish(writers=False)
    with p.restart(grants=set()):
        observe(p.d, turn, "writers_gone", p.target(turn), reconcile=True)
        assert p.d.inspect(p.run)["cancel_requested"]
        with refused("revoked"):
            p.capture()
