"""Trusted setup and explicit decisions. No actor, credentials or application services."""

import json
import subprocess
from pathlib import Path

import pytest

from abel_core import gitbox, run_checks as checks
from abel_core.permissions import Policy
from abel_core.run_adapters import request_id
from abel_core.run_evidence import Delivery
from abel_core.run_jobs import Begin, Mission, Step
from abel_core.run_resources import DAY
from abel_core.run_state import digest
from abel_core.run_verification import VerificationRuns
from adapter_lab import Lab, adapter
from phase_c_lab import Pilot, git
from test_runs import decide, token


class Offline(Lab):
    def __init__(self, path, *, source=checks.BASE, human=False):
        self.home = Path(path)
        self.policy = Policy.default(self.home)
        super().__init__(path / "desk", adapter(), adapter("headless"))
        self.name, self.base, self.top = self.generation(source)
        scope = Mission(**checks.CRITERIA, maximum=0, duration_ms=DAY, checkout=self.name,
                        base=self.base, profile=self.routes[0].profile, boundary=DAY, human=human,
                        registry=self.d.registry(), prerequisite=self.d.prerequisite)
        first = self.d.request(Begin(project=1, request=token(), scope=scope))
        self.run = self.d.request(decide(first["challenge"]))["run"]
        self.grant = self.d.inspect(self.run)["grant_digest"]
        self.d.protect(self.run, self.base)
        Pilot.finish(self)

    def generation(self, source):
        name = token()
        root = self.home / "fixtures" / name
        private = root / "private"
        generation = private / ("generation-" + token())
        generation.mkdir(parents=True)
        (private / "current").write_text(json.dumps(generation.name))
        repo = generation / "repository.git"
        git(root, "init", "--bare", "--template=", "-b", "main", str(repo))
        seed = root / "seed"
        seed.mkdir()
        for filename, body in (checks.SUPPORT | {checks.TASK: checks.BASE}).items():
            (seed / filename).write_bytes(body)
        git(repo, "--work-tree", str(seed), "add", "-A")
        stamp = "2001-01-01T00:00:00Z"
        subprocess.run([gitbox.GIT, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.org",
                        "--work-tree", str(seed), "commit", "-qm", "Synthetic integer baseline"],
                       cwd=repo, env=gitbox.ENV | dict(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp),
                       check=True, timeout=5, capture_output=True)
        base = git(repo, "rev-parse", "HEAD")
        top = root / "worktrees" / "candidate"
        git(repo, "worktree", "add", "-qb", "fixture-" + name, str(top))
        (top / checks.TASK).write_bytes(source)
        return name, base, top

    def open(self, **kw):
        self.d = VerificationRuns(self.path, lambda: self.now, self.fake, adapters=self.routes,
                                  policy=self.policy, cutover=self.cutover, prerequisite=digest("fixture"), **kw)
        if not self.d.projects():
            self.d._do(lambda db: db.execute("INSERT INTO projects VALUES(1,'Fixture','/synthetic')"))
        return self.d

    def fake(self, ticket):
        self.calls.append(ticket)
        result = Delivery(ticket=ticket, request=request_id(ticket), reported=self.routes[0].profile,
                          identity=None if ticket.operation == "stop" else ticket.operation + token())
        self.history[ticket.effect] = result
        return result

    def restart(self, **kw):
        self.d.close()
        return self.open(**({"grants": {self.grant}} | kw))

    def freeze(self):
        self.artifact = self.d.freeze(self.run)["id"]
        return self.artifact

    def step(self, kind):
        checkout = None
        if kind == "correct":
            checkout, base, self.next_top = self.generation((self.top / checks.TASK).read_bytes())
            assert base == self.base
        return Step(run=self.run, artifact=self.artifact, kind=kind, checkout=checkout)

    def approve(self, step):
        self.wire, self.shown = self.d.preview_step(step)
        self.request = token()
        return self.d.confirm_step(step, self.shown, self.request)["effect"]

    def do(self, kind):
        step = self.step(kind)
        result = self.d.perform(self.approve(step))
        if result == "revised":
            self.top = self.next_top
        return result

    def status(self):
        return self.d.status(self.run, self.artifact)


@pytest.fixture
def offline(tmp_path):
    p = Offline(tmp_path)
    yield p
    p.d.close()
