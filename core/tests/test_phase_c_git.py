"""Real temporary bare repositories, linked indexes and protected Git readers."""

import json
import os
import subprocess

import pytest

from abel_core import agent_git, audit, cli, git_state, gitbox, guest
from abel_core.desk_store import DeskError
from abel_core.run_storage import sha
from abel_core.worktrees import Worktrees
from phase_c_lab import ALL, REVIEWER, VERIFIER, Pilot, git, pilot, receiver  # noqa: F401
from test_git_isolation import saved
from test_runs import observe, refused, send, token


def test_staged_only_and_dirty_layers(pilot):
    p = pilot
    source = p.top / "source"
    source.write_bytes(b"index only\n")
    git(p.top, "add", "source")
    first = p.d.snapshot(p.run, ("source",), recipients=ALL)
    layers = first["revision"]["layers"]
    assert layers["index"] == layers["work"] != layers["base"]
    assert layers["index"]["source"]["sha"] == sha(b"index only\n")
    source.write_bytes(b"working\n")
    (p.top / "deleted").unlink()
    (p.top / "mode").chmod(0o755)
    git(p.top, "mv", "old", "new")
    (p.top / "binary").write_bytes(b"\0\xff")
    (p.top / "untracked").write_text("extra\n")
    m = p.d.snapshot(p.run, ("source", "deleted", "mode", "old", "new", "binary", "untracked"),
                     recipients=ALL)
    layers = m["revision"]["layers"]
    base, index, work = (layers[k] for k in ("base", "index", "work"))
    assert base["source"]["sha"] == sha(b"source\n")
    assert index["source"]["sha"] == sha(b"index only\n")
    assert work["source"]["sha"] == sha(b"working\n")
    assert base["deleted"] == index["deleted"] and "deleted" not in work
    assert "old" not in index and base["old"] == index["new"] == work["new"]
    assert m["revision"]["staged"]["renamed"] == {"old": "new"}
    assert m["revision"]["unstaged"]["deleted"] == ["deleted"]
    assert base["mode"]["mode"] == "100644" and work["mode"]["mode"] == "100755"
    assert not work["binary"]["text"] and work["binary"]["sha"] == sha(b"\0\xff")
    assert "untracked" not in index and "untracked" not in base
    with refused("unavailable"):
        p.approve(p.packet_for(m, REVIEWER, "work", "binary"))
    with refused("superseded"):
        p.approve(p.packet_for(first, VERIFIER, "index", "source"))
    calls = []
    p.d.deliver(p.approve(p.packet_for(m, VERIFIER, "index", "source")), VERIFIER, receiver(VERIFIER, calls))
    assert calls[0][1] == {"index/source": b"index only\n"}


def test_only_selected_files_no_history_or_instructions(pilot, monkeypatch):
    p = pilot
    for name in ("AGENTS.md", "ignored", "CLAUDE.md", "pytest.ini", "unrelated", ".env"):
        (p.top / name).write_text("decoy")
    (p.top / "source").write_text("candidate material")
    monkeypatch.setenv("INHERITED_FIXTURE", "private decoy")
    popen = subprocess.Popen

    def checked(argv, **kwargs):
        assert "candidate material" not in str(argv)
        assert "INHERITED_FIXTURE" not in kwargs["env"]
        assert str(p.path) not in str(argv) and str(p.top) not in str(argv)
        return popen(argv, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", checked)
    m = p.d.snapshot(p.run, ("source",), recipients=ALL)
    assert m["revision"]["omitted"]["AGENTS.md"] == "ignored"
    for role in (VERIFIER, REVIEWER):
        calls = []
        p.d.deliver(p.approve(p.packet_for(m, role, "work", "source")), role, receiver(role, calls))
        assert calls[0][1] == {"work/source": b"candidate material"}
        assert all(text not in str(calls) for text in ("decoy", "history", ".git", "AGENTS", "other"))
    with refused("ignored"):
        p.d.snapshot(p.run, ("ignored",))


@pytest.mark.parametrize("name", ["../", ".git", "AGENTS.md", "agents.MD", "CLAUDE.md", "build.zip",
                                  "pyproject.toml", ".claude/settings.json", "Gemini.md", "/other", "x//file"])
def test_no_implicit_evidence_paths(pilot, name):
    with refused("unsupported_path"):
        pilot.d.snapshot(pilot.run, (name,))


@pytest.mark.parametrize("case", ["link", "fifo", "hardlink", "attributes", "submodule", "out_of_scope",
                                  "conflict", "intent_to_add", "duplicate", "changed", "replaced"])
def test_incomplete_or_unsupported_tree(pilot, case):
    p = pilot
    path = p.top / "extra"
    if case == "link":
        path.symlink_to(p.top / "source")
    elif case == "fifo":
        os.mkfifo(path)
    elif case == "hardlink":
        os.link(p.top / "source", path)
    elif case == "attributes":
        (p.top / ".gitattributes").write_text("* text\n")
    elif case == "submodule":
        git(p.top, "update-index", "--add", "--cacheinfo", f"160000,{p.base},extra")
    elif case == "out_of_scope":
        (p.top / "other").write_text("surprise")
    elif case == "conflict":
        git(p.top, "update-index", "--assume-unchanged", "source")
    elif case == "intent_to_add":
        path.write_text("extra")
        git(p.top, "add", "-N", "extra")
    elif case == "duplicate":
        (p.top / "Source").write_text("other")
    else:
        def change(point):
            if point == "staged":
                path = p.top / "source"
                if case == "replaced":
                    path.rename(p.home / "retained")
                    path.write_bytes((p.home / "retained").read_bytes())
                else:
                    path.write_text("edit")
        p.d.checkpoint = change
    with pytest.raises(DeskError):
        p.d.snapshot(p.run, ("source",))
    inv = p.d.inventory(p.run)
    assert not inv["artifacts"]
    if case in ("changed", "replaced"):
        assert len(inv["orphans"]) == 1


def test_writer_fence_and_nonblocking_locks(tmp_path):
    p = Pilot(tmp_path, start=False)
    with p.d:
        with refused("quarantine"):
            send(p.d, p.run)
        assert not p.calls
        p.d.protect(p.run, p.base)
        t = p.finish(writers=False)
        with refused("not_ready"):
            p.d.snapshot(p.run, ("source",))
        observe(p.d, t, "writers_gone", p.target(t))
        with git_state.exclusive(gitbox.Layout(p.top, p.repo, p.own)):
            with refused("git_busy"):
                p.d.snapshot(p.run, ("source",))
        m = p.d.snapshot(p.run, ("source",), recipients=ALL)
        effect = p.approve(p.packet_for(m, REVIEWER, "work", "source"))
        lock = p.own / "index.lock"
        lock.write_bytes(b"busy")
        with refused("git_busy"):
            p.d.deliver(effect, REVIEWER, pytest.fail)
        assert lock.read_bytes() == b"busy"


@pytest.mark.parametrize("what", ["work", "index", "base", "tip", "head"])
def test_t11_immutable_history_and_permanent_invalidation(pilot, what):
    p = pilot
    m = p.d.snapshot(p.run, ("source",), recipients=ALL)
    selection = p.packet_for(m, REVIEWER, "work", "source")
    effect = p.approve(selection)
    blob = p.d._vault(p.run).path / m["id"]
    original = blob.read_bytes()
    if what in ("base", "tip"):
        # A second valid commit object, never created by the collector.
        other = git(p.repo, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "fixture advance")
        ref = "main" if what == "base" else p.ref
        git(p.repo, "update-ref", "refs/heads/" + ref, other)
    elif what == "head":
        (p.own / "HEAD").write_text("ref: refs/heads/main\n")
    else:
        (p.top / "source").write_text("different")
        if what == "index":
            git(p.top, "add", "source")
            (p.top / "source").write_text("source\n")
    p.restart()
    reason = "base_moved" if what == "base" else "stale_candidate"
    with refused(reason):
        p.d.deliver(effect, REVIEWER, pytest.fail)
    p.restart()
    inv = p.d.inventory(p.run)
    assert inv["artifacts"][m["id"]]["status"] == reason
    assert inv["deliveries"][0]["state"] == "held"
    assert blob.read_bytes() == original
    with refused(reason):
        p.d.proposal(p.run, selection)


def assert_held(p, monkeypatch):
    before = saved(p.repo)
    at = gitbox.Layout(p.top, p.repo, p.own)
    monkeypatch.setattr(audit, "default_audit_path", lambda: p.root / "audit.jsonl")
    monkeypatch.setattr("builtins.input", lambda question: pytest.fail("no publication prompt"))
    job = agent_git.Publication(str(p.own), p.ref, p.base, "1"*40, "", "", "")
    with pytest.raises(gitbox.Unsafe):
        agent_git.publish(at, job)
    monkeypatch.setattr(guest, "_check_socket", lambda _: None)
    with pytest.raises(gitbox.Unsafe):
        guest.mounts(p.home / "fake", p.top, p.home, p.home / "display", p.home / "hook", str(p.repo))
    monkeypatch.setattr(agent_git, "publish", lambda *args: pytest.fail("publication"))
    for action in (lambda: agent_git.sync(at), lambda: agent_git.sync(at, expected=("fake",)),
                   lambda: agent_git.prepare(p.top, p.repo), lambda: agent_git.plan(at),
                   lambda: agent_git._confirm(at)):
        with pytest.raises((gitbox.Unsafe, FileNotFoundError)):
            action()
    assert cli.main(["git-sync", str(p.top)]) == 1
    trees = Worktrees(p.top.parent)
    for action in (lambda: trees.changed(str(p.top), p.base), lambda: trees.check(str(p.top)),
                   lambda: trees.remove(str(p.top), str(p.repo)),
                   lambda: trees.undo(str(p.top), str(p.repo), p.ref, p.base)):
        with pytest.raises(DeskError):
            action()
    with refused("quarantine"):
        p.start(checkout=p.name)
    assert saved(p.repo) == before and p.top.exists()


@pytest.mark.parametrize("code", [0, 1, -9])
def test_exit_sync_inspection_reopen_removal_never_publish(tmp_path, code, monkeypatch):
    p = Pilot(tmp_path, start=False)
    p.d.protect(p.run, p.base)
    before = saved(p.repo)
    p.finish(code)
    p.restart()
    with p.d:
        if code:
            with refused("failed_exit"):
                p.d.snapshot(p.run, ("source",))
        assert_held(p, monkeypatch)
        assert before == saved(p.repo)


@pytest.mark.parametrize("damage", ["generation", "pointer", "missing", "conflict", "partial", "commondir"])
def test_damaged_association_cannot_select_manual(pilot, damage, monkeypatch):
    p = pilot
    if damage in ("generation", "pointer"):
        pointer = p.private / "current"
        if damage == "pointer":
            pointer.rename(p.private / "saved")
        else:
            other = p.private / ("generation-" + token())
            other.mkdir()
            pointer.write_text(json.dumps(other.name))
    elif damage == "commondir":
        file = p.own / "commondir"
        file.rename(p.own / "former")
        file.write_text("../..\n")
    else:
        def corrupt(db):
            # Simulate storage damage below the append-only desk API.
            db.execute("DROP TRIGGER immutable_managed_holds_UPDATE")
            if damage == "missing":
                db.execute("DROP TRIGGER immutable_managed_holds_DELETE")
                db.execute("DELETE FROM managed_holds")
            else:
                db.execute("UPDATE managed_holds SET " + (
                    "binding='{}'" if damage == "partial" else "fingerprint='other'"))
        p.d._do(corrupt)
    p.restart()
    with pytest.raises(DeskError):
        p.d.snapshot(p.run, ("source",))
    assert_held(p, monkeypatch)


@pytest.mark.parametrize("scanner", ["missing", "reject"])
def test_no_repository_hook_can_substitute_for_trusted_checks(pilot, scanner, monkeypatch):
    p = pilot
    hooks = p.home / "untrusted"
    if scanner == "reject":
        hooks.mkdir()
        script = hooks / "pre-commit"
        script.write_text("#!/bin/sh\nexit 1\n")
        script.chmod(0o700)
    # A fixture repository's local hook setting can never prove parity.
    with (p.repo / "config").open("a") as out:
        out.write(f"[core]\nhooksPath={hooks}\n")
    with refused("unsupported_git"):
        p.d.snapshot(p.run, ("source",))
    assert_held(p, monkeypatch)


def test_t11_earlier_receipt_stays_historical(pilot):
    p = pilot
    m = p.d.snapshot(p.run, ("source",), recipients=ALL)
    selection = p.packet_for(m, REVIEWER, "work", "source")
    p.d.deliver(p.approve(selection), REVIEWER, receiver(REVIEWER, []))
    (p.top / "source").write_text("new revision")
    inv = p.d.inventory(p.run)
    assert inv["deliveries"][0]["state"] == "received"
    assert inv["artifacts"][m["id"]]["status"] == "stale_candidate"
    (p.top / "source").write_text("source\n")
    with refused("stale_candidate"):
        p.d.proposal(p.run, selection)



def test_moved_base_while_staging_never_installs_manifest(pilot):
    p = pilot

    def change(point):
        if point == "staged":
            (p.repo / "refs/heads/main").write_text("1" * 40 + "\n")

    p.d.checkpoint = change
    with refused("base_moved"):
        p.d.snapshot(p.run, ("source",))
    inventory = p.d.inventory(p.run)
    assert not inventory["artifacts"] and len(inventory["orphans"]) == 1
