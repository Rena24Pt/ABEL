"""Trusted setup of a private fixture. No host Git on candidate-controlled metadata."""

import json
import subprocess
from pathlib import Path

import pytest

from abel_core import gitbox
from abel_core.permissions import Policy
from abel_core.run_artifacts import ArtifactRuns
from abel_core.run_delivery import Acknowledgement, Pick, Recipient, Selection
from abel_core.run_storage import sha
from adapter_lab import Lab
from test_runs import observe, send, token


WORKER = Recipient(role="worker", identity="one", destination="worker_box", channel="files")
REVIEWER = Recipient(role="reviewer", identity="two", destination="fresh_box", channel="structured")
VERIFIER = Recipient(role="verifier", identity="three", destination="offline", channel="files")
ALL = (WORKER, REVIEWER, VERIFIER)


def git(where, *args):
    return subprocess.run([gitbox.GIT, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.org",
                           *args], cwd=where, env=gitbox.ENV, check=True, capture_output=True,
                          timeout=5).stdout.decode().strip()


class Pilot(Lab):
    def __init__(self, path, *, start=True):
        self.home = Path(path)
        self.policy = Policy.default(self.home)
        inputs = self.home / "inputs"
        inputs.mkdir(mode=0o700)
        self.report = inputs / "note.md"
        self.report.write_bytes(b"selected local report\n")
        super().__init__(path / "desk")
        self.name = token()
        self.root = self.home / "fixtures" / self.name
        self.private = self.root / "private"
        self.generation = self.private / ("generation-" + token())
        self.repo = self.generation / "repository.git"
        self.top = self.root / "worktrees" / "candidate"
        self.own = self.repo / "worktrees" / "candidate"
        self.ref = "fixture-" + self.name
        self.generation.mkdir(parents=True)
        (self.private / "current").write_text(json.dumps(self.generation.name))
        git(path, "init", "--bare", "--template=", "-b", "main", str(self.repo))
        seed = self.home / "seed"
        seed.mkdir()
        for name in ("source", "deleted", "old", "mode", "other"):
            (seed / name).write_text(name + "\n")
        (seed / ".gitignore").write_text("AGENTS.md\nignored\nbuild/\n")
        git(self.repo, "--work-tree", str(seed), "add", "-A")
        git(self.repo, "--work-tree", str(seed), "commit", "-qm", "private history decoy")
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "worktree", "add", "-qb", self.ref, str(self.top))
        self.run = self.start(checkout=self.name)
        self.grant = self.d.inspect(self.run)["grant_digest"]
        if start:
            self.d.protect(self.run, self.base)
            self.finish()

    def finish(self, code=0, writers=True):
        send(self.d, self.run)
        t = send(self.d, self.run)
        self.emit(t, 1, "executing")
        self.emit(t, 2, "completed")
        self.d.exited(t, self.target(t), code)
        if writers:
            observe(self.d, t, "writers_gone", self.target(t))
        return t

    def open(self, **kw):
        self.d = ArtifactRuns(self.path, lambda: self.now, self.fake, adapters=self.routes,
                              policy=self.policy, cutover=self.cutover, **kw)
        if not self.d.projects():
            self.d.add_project(str(self.home / "fixtures"))
        return self.d

    def restart(self, **kw):
        self.d.close()
        return self.open(**({"grants": {self.grant}} | kw))

    def capture(self, **kw):
        return self.d.report(self.run, self.report.name, sha(self.report.read_bytes()), **kw)

    def packet_for(self, m, target=WORKER, layer="report", name="report.txt"):
        return Selection(recipient=target, expires=self.now + 5000, missing=("checks",),
                         items=(Pick(artifact=m["id"], layer=layer, name=name),))

    def approve(self, selection):
        _, mark = self.d.proposal(self.run, selection)
        return self.d.approve(self.run, selection, mark)


def receiver(target, calls):
    def receive(effect, packet, brief, take):
        if brief:
            parsed = json.loads(brief)
            files = {f["path"]: take(f["path"]) for f in parsed["read_only"]}
        else:
            wire = json.loads(take())
            parsed = wire["brief"]
            files = {k: v.encode() for k, v in wire["files"].items()}
        calls.append((parsed, files))
        return Acknowledgement(effect=effect, packet=packet, recipient=target)
    return receive


@pytest.fixture
def pilot(tmp_path):
    p = Pilot(tmp_path)
    yield p
    p.d.close()
