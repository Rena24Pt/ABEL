"""A scripted peer, with calls and receipts outside the simulated executor lifetime."""

import json

import pytest

from abel_core.run_adapters import AdapterRuns, request_id
from abel_core.run_evidence import (Assignment, CONSUMERS, Cutover, Delivery, Opaque, Profile,
                                    Start, Structured)
from abel_core.run_resources import DAY
from test_runs import create, decide, send, token


def adapter(mode="app", **changes):
    role = changes.pop("role", "reviewer" if mode == "headless" else "worker")
    profile = Profile(role=role, provider="synthetic", account="private_" + role, model="private_model",
                      effort="fixed", mode=mode, version="fixture_1")
    if mode == "terminal":
        return Opaque(profile=profile)
    return Structured(profile=profile, **(dict(valid_until=5*DAY, quota=20, reset=4*DAY,
                                               included_only=True) | changes))


class Lab:
    def __init__(self, path, *routes):
        self.path = path
        self.now = DAY + 100
        self.calls = []
        self.history = {}
        self.delay = set()
        self.routes = routes or (adapter(),)
        self.cutover = Cutover(boundary=DAY, joined=CONSUMERS, legacy_stopped=True, outstanding=0)
        self.open()

    def open(self, **kw):
        self.d = AdapterRuns(self.path, lambda: self.now, self.fake, adapters=self.routes,
                             cutover=self.cutover, **kw)
        if not self.d.projects():
            self.d.add_project("/synthetic")
        return self.d

    def fake(self, t):
        self.calls.append(t)
        if t.operation == "stop":  # May arrive during takeover, before open() returns.
            p = Profile.model_validate(json.loads(t.binding)["profile"])
        else:
            p = Assignment.model_validate_json(self.d.inspect(t.run)["scope"]).profile
        identity = None if t.operation in ("reply", "stop") else t.operation + token()
        if t.operation == "thread" and t.binding:
            identity = json.loads(t.binding)["resume"]
        local = t.operation == "stop" and json.loads(t.binding)["target"] == "local"
        self.history[t.effect] = Delivery(ticket=t, request=request_id(t), identity=identity,
                                          reported=None if p.mode == "terminal" or local else p)
        if t.operation not in self.delay:
            return self.history[t.effect]

    def choice(self, index=0, **changes):
        p = self.routes[index].profile
        scope = create(role=p.role, transport="opaque" if p.mode == "terminal" else "structured").scope
        assignment = Assignment(**(scope.model_dump() | dict(profile=p, boundary=self.cutover.boundary) | changes))
        first = self.d.request(Start(project=1, request=token(), scope=assignment))
        return decide(first["challenge"])

    def start(self, **kw):
        return self.d.request(self.choice(**kw))["run"]

    def turn(self, **kw):
        r = self.start(**kw)
        send(self.d, r)
        return send(self.d, r)

    def packet(self, ticket, sequence, kind, **body):
        receipt = self.history[ticket.effect]
        return dict(ticket=ticket.model_dump(), request=receipt.request, reported=receipt.reported.model_dump(),
                    turn=receipt.identity, event=token(), sequence=sequence, body=dict(kind=kind, **body))

    def emit(self, ticket, sequence, kind, **body):
        return self.d.frame(ticket, wire(self.packet(ticket, sequence, kind, **body)))

    def target(self, t):
        return self.history[t.effect].identity


def wire(value):
    return json.dumps(value).encode() + b"\n"


@pytest.fixture
def peer(tmp_path):
    made = []

    def make(*routes):
        lab = Lab(tmp_path / str(len(made)), *routes)
        made.append(lab)
        return lab

    yield make
    for lab in made:
        lab.d.close()
