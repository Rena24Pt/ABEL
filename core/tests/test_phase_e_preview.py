"""Record only the public v1 projection. No guest program or live desk."""

import json
import re
import tempfile
from pathlib import Path

import pytest

from abel_core import run_sandbox
from abel_core.run_pilot_view import Budget, Event, Evidence, View
from phase_e_lab import LabE
from test_phase_d_recovery import simulated_reply
from test_phase_e import git_bytes


FIXTURES = Path(__file__).resolve().parents[2] / "avatar/src/mission_control"
FIELDS = {
    View: """schema_version project run version cursor events policy stage actor decision
             exception hold cancelled audit_pending revision snapshot checks findings budget
             history acceptance acceptance_current evidence_current""",
    Event: "sequence id at actor kind operation effect exception",
    Evidence: "job role actor operation id snapshot outcome example",
    Budget: """corrections checks reviews active_left_ms wait_left_ms deadline occupied
               reserved_units paid_overage""",
}


def record(home, policy):
    for model, names in FIELDS.items():
        assert set(model.model_fields) == set(names.split())
    assert run_sandbox.execute is simulated_reply
    lab = LabE(home)
    pages, owners = [], []
    before = git_bytes(lab)

    def capture():
        cursor = pages[-1].cursor if pages else 0
        view = lab.api.view(lab.run, cursor)
        assert view.cursor == view.version > cursor and len(pages) < 12
        assert [e.sequence for e in view.events] == list(range(cursor + 1, view.cursor + 1))
        for event in view.events:
            if event.actor == "fixture_owner":
                action = event.operation
                if action == "deliver":
                    # The event has an effect, no job ID. Use the same effect's dispatch.
                    action, = [e.operation for e in view.events if e.effect == event.effect
                               and e.kind == "dispatch" and e.operation != "deliver"]
                owners.append("request" if action == "create" else action)
        assert owners == lab.intents
        pages.append(view)
        return view

    with lab.d:
        lab.request(policy)
        assert capture().decision == "start"
        lab.now += 12_000
        lab.choose("start")
        lab.now += 38_000
        lab.finish_worker()
        assert capture().stage == "verify"
        # Published job identities for the ordinary D/E fixture, including the
        # correction's *input* snapshot. The next capture pins its output.
        for job, op, result in [(2, "verify", "failed"), (3, "correct", "revised"),
                                (4, "verify", "pass"), (5, "review", "changes"),
                                (6, "correct", "revised"), (7, "verify", "pass"),
                                (8, "review", "clean")]:
            source = pages[-1].snapshot
            if policy == "step" and op != "verify":
                lab.now += 15_000
                lab.choose(op)
            else:
                assert lab.advance() == op
            assert lab.advance() == result
            if op == "correct":
                assert lab.advance() == "capture"
            view = capture()
            evidence, = [e for e in view.history if e.job == job]
            assert (evidence.operation, evidence.outcome, evidence.snapshot) == (op, result, source)
            assert (source != view.snapshot) == (op == "correct")
        assert view.stage == "awaiting_owner" and not view.acceptance
        assert (view.budget.checks, view.budget.corrections, view.budget.reviews) == (3, 2, 2)
        lab.now += 21_000
        lab.choose("accept")
        final = capture()
        assert final.acceptance_current and final.acceptance
        assert len(owners) == (7 if policy == "step" else 3)
        assert git_bytes(lab) == before
        data = "\n".join(v.model_dump_json() for v in pages) + "\n"
        assert len(data) <= 64 * 1024 and lab.decoy.decode() not in data and "/" not in data
        return data


def public_trace(data):
    # Fresh labs generate fresh opaque IDs. Compare all fields, preserving ID
    # equality across pages, roles and links, and compare tree digests literally.
    ids = {}

    def normalize(obj):
        for field in ("run", "id", "effect", "snapshot", "acceptance"):
            if obj.get(field):
                value = obj[field]
                assert re.fullmatch("[0-9a-f]{32}", value)
                obj[field] = ids.setdefault(value, len(ids))
        return obj

    pages = []
    for line in data.splitlines():
        view = View.model_validate_json(line)
        assert json.loads(line) == view.model_dump(mode="json")
        pages.append(json.loads(line, object_hook=normalize))
    return pages


@pytest.mark.parametrize("policy", ["step", "scoped"])
def test_preview_matches_lab(tmp_path, monkeypatch, policy):
    monkeypatch.setattr(run_sandbox, "execute", simulated_reply)
    saved = (FIXTURES / f"{policy}.jsonl").read_text()
    assert public_trace(saved) == public_trace(record(tmp_path, policy))


if __name__ == "__main__":
    # Write only new files in a fresh private directory for comparison.
    folder = Path(tempfile.mkdtemp(prefix="abel-preview-"))
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(run_sandbox, "execute", simulated_reply)
        for name in ("step", "scoped"):
            capture = record(folder / name, name)
            public_trace(capture)
            with (folder / f"{name}.jsonl").open("x") as out:
                out.write(capture)
    print(folder)
