"""Private trusted provisioning. No Run or authority exists until the test submits an Order."""

import json
import os
from pathlib import Path
from uuid import uuid4

from abel_core import run_checks as checks
from abel_core.permissions import Policy
from abel_core.run_adapters import request_id
from abel_core.run_evidence import CONSUMERS, Cutover, Delivery
from abel_core.run_pilot import Pilot, _Desk
from abel_core.run_pilot_state import Choice, Fixture
from abel_core.run_resources import DAY
from abel_core.run_state import digest
from abel_core.run_storage import sha
from adapter_lab import Lab, adapter
from phase_d_lab import Offline
from test_runs import observe, token


def answer(card, request=None):
    return Choice(request=request or token(), yes=True, **{k: getattr(card, k) for k in
                  ("action", "run", "project", "version", "digest", "challenge", "shown")})


class LabE:
    generation = Offline.generation
    emit = Lab.emit
    packet = Lab.packet

    def __init__(self, path, *, existing=False, now=DAY + 100, **kw):
        self.home = Path(path)
        self.now = now
        self.routes = (adapter(), adapter("headless"))
        self.cutover = Cutover(boundary=DAY, joined=CONSUMERS, legacy_stopped=True, outstanding=0)
        self.history = {}
        self.calls = []
        self.intents = []
        self.extract = self.home / "inputs" / "extract.txt"
        self.counter = self.home / "counter"
        if not existing:
            self.home.mkdir(mode=0o700, exist_ok=True)
            self.extract.parent.mkdir(mode=0o700)
            self.decoy = uuid4().hex.encode()
            (self.home / "private.txt").write_bytes(self.decoy)
            self.extract.write_bytes(b"Selected observation: positive inputs should double.\n")
            (self.home / "raw.txt").write_bytes(self.extract.read_bytes() + self.decoy)
            names, bases, self.tops = zip(*(self.generation(body) for body in
                                            (checks.BASE, checks.BASE, checks.PARTIAL)))
            assert len(set(bases)) == 1
            fixture = Fixture(base=bases[0], checkouts=names, extract=sha(self.extract.read_bytes()))
            (self.home / "fixture").write_text(fixture.model_dump_json())
        self.fixture = Fixture.model_validate_json((self.home / "fixture").read_bytes())
        self.open(**kw)

    def open(self, **kw):
        self.d = _Desk(self.home / "desk", lambda: self.now, self.fake, policy=Policy.default(self.home),
                       prerequisite=digest("pilot"), fixture=self.fixture, adapters=self.routes,
                       cutover=self.cutover, **kw)
        self.api = Pilot(self.d)
        if not self.d.projects():
            self.d._do(lambda db: db.execute("INSERT INTO projects VALUES(1,'Fixture','/synthetic')"))
        return self.d

    def restart(self, **kw):
        self.d.close()
        return self.open(**({"grants": {self.grant}} | kw))

    def fake(self, ticket, wire):
        self.calls.append((ticket, wire))
        local = ticket.operation == "stop" and json.loads(ticket.binding)["target"] == "local"
        result = Delivery(ticket=ticket, request=request_id(ticket), reported=None if local else self.routes[0].profile,
                          identity=None if ticket.operation == "stop" else ticket.operation + token())
        self.history[ticket.effect] = result
        return result

    def request(self, policy="step", human=False):
        self.order = self.d.prepare(token(), policy, human)
        self.intents.append("request")
        reply = self.d.order(self.order)
        self.run = reply["run"]
        self.grant = reply["challenge"]["digest"]
        return reply

    def choose(self, action=None):
        self.preview = self.d.decision(self.run, action)
        self.choice = answer(self.preview)
        self.intents.append(self.choice.action)
        return self.d.choose(self.choice)

    def initial(self):
        self.choose("start")
        self.finish_worker(self.preview.wire)

    def finish_worker(self, expected=None):
        assert self.advance() == "thread"
        assert self.advance() == "turn"
        t, wire = self.calls[-1]
        assert expected is None or wire == expected
        target = self.history[t.effect].identity
        self.emit(t, 1, "executing")
        self.emit(t, 2, "completed")
        self.d.exited(t, target, 0)
        observe(self.d, t, "settle", target, cents=0)
        observe(self.d, t, "writers_gone", target)
        assert self.advance() == "capture"

    def advance(self):
        return self.d.advance(self.run)

    def count(self, label):
        with self.counter.open("ab") as out:
            out.write(label.encode()+b"\n")
            out.flush()
            os.fsync(out.fileno())

    def stage(self):
        return self.d.position(self.run)["stage"]
