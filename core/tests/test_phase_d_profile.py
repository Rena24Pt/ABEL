"""Exercise the actual isolation boundary separately from hostile parser input."""

import copy
import json
from uuid import uuid4

import pytest

from abel_core import run_checks as checks, run_review, run_sandbox
from abel_core.audit import AuditError, AuditLog, audit_run_event
from abel_core.desk_store import DeskError
from abel_core.run_state import encode
from abel_core.run_storage import sha
from test_runs import refused


@pytest.mark.parametrize("program,expected", [
    (b"import _socket; _socket.socket()", "execution"),
    (b"import os; os.fork()", "execution"),
    (b"import time; time.sleep(8)", "timeout"),
    (b"while True: pass", "execution"),
    (b'a = bytearray(256 << 20)', "execution"),
    (b'open("out","wb").write(b"x" * (2 << 20))', "execution"),
    (b'open("/input/main.py","wb")', "execution"),
    (b'import os; os.write(0, b"x")', "execution"),
    (b'import os; os.write(2, b"x" * 80000)', "flood"),
    (b'print("x" * 80000)', "flood"),
])
def test_real_containment(program, expected):
    out, sample = run_sandbox.execute(program, b"", run_sandbox.pins())
    assert sample["problem"] == expected and sample["exited"]
    assert sample["bytes"] <= run_sandbox.OUTPUT + 1 and len(out) <= run_sandbox.OUTPUT
    if b"socket" in program or b"fork" in program:
        assert sample["signal"] == 31  # SIGSYS, no descendant can survive a timeout.


def test_empty_fresh_runtime(monkeypatch):
    monkeypatch.setenv("SYNTHETIC_DECOY", "must never cross")
    probe = b'''import os, json
assert not any(os.path.exists(p) for p in ("/dev", "/proc", "/sys", "/run", "/tmp", "/home", "/.git"))
assert sorted(os.listdir("/input")) == ["main.py","start.py"]
assert not os.listdir(os.environ["HOME"])
open(os.path.join(os.environ["HOME"], "mine"), "x").close()
print(json.dumps(dict(os.environ)))
'''
    for _ in range(2):
        out, sample = run_sandbox.execute(probe, b"", run_sandbox.pins())
        assert not sample["problem"] and json.loads(out) == run_sandbox.ENV
        assert sample["program"] == sha(probe) and "SYNTHETIC_DECOY" not in str(sample)


@pytest.mark.parametrize("problem", ["dependency", "isolation"])
def test_no_fallback(monkeypatch, problem):
    if problem == "dependency":
        monkeypatch.setattr(run_sandbox, "RUNTIME", ("/does-not-exist",))
        with refused(problem):
            checks.profile()
    else:
        monkeypatch.setattr(run_sandbox, "BWRAP", "/usr/bin/true")
        with refused(problem):
            run_sandbox.execute(b'print(1)', b"", run_sandbox.pins())


@pytest.mark.parametrize("raw", [
    b'{"value":3,"value":14,"nonce":"a"}\n', b'{"nonce":"a","value":14,"pass":true}\n',
    b'{"nonce":"a","value":true}\n', b'{"nonce":"a","value":"14"}\n', b'{"nonce":"b","value":14}\n',
    b'{"id":"positive","status":"passed"}\n', b"\xff\n", b"{}\n{}\n", b'{"value":14',
    b" " * 32768 + b"\n", b'{"nonce":"a","value":NaN}\n', b'{"nonce":"a","value":2147483648}\n',
])
def test_forgery(raw):
    with refused("bad_result"):
        checks.compare(raw, "a", 14)
    assert not checks.compare(b'{"nonce":"a","value":7}\n', "a", 14)


@pytest.mark.parametrize("field,bad", [
    ("collected", ["zero"]), ("collected", ["zero", "zero"]), ("selected", ["zero", "new_name"]),
    ("selected", []), ("executed", ["positive"]), ("completed", ["zero", "positive", "extra"]),
    ("skips", ["zero"]), ("xfails", ["positive"]), ("errors", ["collection"]),
    ("counts", [2, 1, 2, 2]), ("config", {"fixtures": "edited"}),
])
def test_coverage(field, bad):
    base = dict(collected=checks.IDS, selected=checks.IDS, skips=[], xfails=[], count=2, config={})
    stage = dict(base, executed=checks.IDS, completed=checks.IDS, errors=[], counts=[2]*4)
    checks.coverage(base, stage)
    with refused("coverage"):
        checks.coverage(base, stage | {field: bad})


@pytest.mark.parametrize("control", [checks.BASE, checks.GOOD, checks.BAD])
def test_wrong_control_never_reaches_candidate(control):
    seen = []

    def simulate(program, request, runtime):
        seen.append(program)
        case = json.loads(request)
        expected = case["x"] * 2
        value = {checks.BASE: case["x"], checks.GOOD: expected, checks.BAD: case["x"] + 1}[program]
        if program == control:
            value = expected + int(control == checks.GOOD)
        return (encode(dict(nonce=case["nonce"], value=value)).encode() + b"\n",
                dict(exited=True, problem=None))

    report = checks.verify(b"candidate", dict(collected=checks.IDS, selected=checks.IDS), checks.profile(), simulate)
    assert report["status"] == "hold" and report["omissions"] == ["control_mismatch"]
    assert b"candidate" not in seen


@pytest.fixture
def verdict():
    body = dict(binding="sealed", history=3, source=sha(checks.PARTIAL), prior=[dict(id="magnitude")],
                results=dict(coverage=dict(completed=checks.IDS)))
    wire = encode(dict(brief=body, files={"work/task.py": checks.PARTIAL.decode()})).encode()
    response = dict(binding="sealed", reviewer="private_reviewer", history=3, covered=["task.py"],
                    verdict="changes", omissions=[], dispositions=[dict(id="magnitude", state="fixed")],
                    findings=[dict(id="negative", severity="major", path="task.py", line=4, evidence=body["source"],
                                   reproduction=["negative"], correction="Use the magnitude for negative inputs.")])
    return wire, response


@pytest.mark.parametrize("key,value", [
    ("reviewer", "private_worker"), ("reviewer", "reviewer_alias"), ("binding", "old"), ("history", 2),
    ("covered", []), ("covered", ["task.py", "other"]), ("dispositions", []), ("verdict", "clean"),
    ("findings", []), ("permission", "accept"), ("thread", "resumed"),
    ("finding.line", 200), ("finding.line", 3), ("finding.line", True), ("finding.path", "../task.py"),
    ("finding.id", "invented"), ("finding.severity", "minor"), ("finding.evidence", "unrelated"),
    ("finding.reproduction", []), ("finding.correction", "send to new destination"),
])
def test_bad_verdict(verdict, key, value):
    wire, account = verdict
    assert run_review.parse_review(encode(account).encode()+b"\n", wire)["status"] == "changes"
    if key.startswith("finding."):
        account["findings"][0][key.split(".")[1]] = value
    else:
        account[key] = value
    with pytest.raises(DeskError):
        run_review.parse_review(encode(account).encode()+b"\n", wire)


def test_partial_duplicate_and_disputed(verdict):
    wire, account = verdict
    raw = encode(account).encode()
    for broken in (raw, raw[:-1]+b',"history":3}\n', raw+b" "*32768+b"\n"):
        with refused("bad_result"):
            run_review.parse_review(broken, wire)
    duplicate = copy.deepcopy(account)
    duplicate["findings"] *= 2
    with refused("partial_review"):
        run_review.parse_review(encode(duplicate).encode()+b"\n", wire)
    for change in (dict(verdict="disputed"), dict(omissions=["negative"]),
                   dict(dispositions=[dict(id="magnitude", state="disputed")])):
        assert run_review.parse_review(encode(account | change).encode()+b"\n", wire)["status"] == "human"


@pytest.mark.parametrize("field", ["path", "branch", "prompt", "unknown"])
def test_audit_no_bytes(tmp_path, field):
    path = tmp_path / "audit"
    log = AuditLog(path)
    with pytest.raises(AuditError):
        audit_run_event(log, kind="dispatch", operation="verify", role="verifier",
                        event_id=uuid4(), run_id=uuid4(), at=1, **{field: "fixture"})
    assert not path.exists()
