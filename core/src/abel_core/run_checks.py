"""D's only owner profile. The host compares values and constructs all coverage itself."""

import json
from typing import Literal
from uuid import uuid4

from abel_core import run_sandbox
from abel_core.desk_store import DeskError
from abel_core.run_evidence import _unique
from abel_core.run_inputs import Input, Token
from abel_core.run_state import digest, encode, require
from abel_core.run_storage import sha

TASK = "task.py"
CRITERIA = dict(goal="Return twice the magnitude of an integer.", check="magnitude_v1",
                constraints="Change only task.py. Preserve the JSON request nonce.",
                output="One integer value and the nonce.")
CASES = (("zero", 0, 0), ("positive", 7, 14))
IDS = [item[0] for item in CASES]
SUPPORT = {
    "cases.json": encode(dict(collected=IDS, selected=IDS, skips=[], xfails=[])).encode(),
    "discovery.ini": b"plugins=none\nmarkers=none\n",
    "fixtures.txt": b"integers\n",
    "deps.lock": b"stdlib only\n",
    "build.txt": b"none\n",
}
PATHS = tuple(sorted((*SUPPORT, TASK)))


def _template(expr):
    return ('import json\nrequest = json.loads(input())\nx = request["x"]\nvalue = ' + expr +
            '\nprint(json.dumps(dict(nonce=request["nonce"], value=value)))\n').encode()


BASE = _template("x")
BAD = _template("x + 1")
PARTIAL = _template("2 * x")
GOOD = _template("2 * abs(x)")


class Profile(Input):
    name: Literal["magnitude_v1"] = "magnitude_v1"
    parser: Literal["strict_integer_v1"] = "strict_integer_v1"
    runtime: run_sandbox.Runtime
    lock: Token
    fixtures: dict[str, str]
    controls: tuple[str, str, str]
    selection: tuple[str, ...]
    assertions: Token
    skips: tuple[()] = ()


def profile():
    return Profile(runtime=run_sandbox.pins(), lock=sha(SUPPORT["deps.lock"]),
                   fixtures={k: sha(v) for k, v in SUPPORT.items()},
                   controls=tuple(map(sha, (BASE, GOOD, BAD))), selection=tuple(IDS), assertions=digest(CASES))


def inventory(revision):
    """Nothing in the project configures discovery, even at the index layer."""
    require(not revision["omitted"] and revision["selection"] == list(PATHS), "coverage")
    for name in ("base", "index", "work"):
        layer = revision["layers"][name]
        require(sorted(layer) == list(PATHS), "coverage")
        for path, item in layer.items():
            require(item["mode"] == "100644" and item["text"], "coverage")
            if path != TASK or name == "base":
                require(item["sha"] == sha(BASE if path == TASK else SUPPORT[path]), "coverage")
    return dict(collected=IDS, selected=IDS, skips=[], xfails=[], count=len(IDS),
                config={k: sha(v) for k, v in SUPPORT.items()})


def strict(raw, schema):
    require(type(raw) is bytes and 0 < len(raw) <= run_sandbox.OUTPUT and raw.endswith(b"\n")
            and raw.count(b"\n") == 1, "bad_result")
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        return schema.model_validate(value)
    except (ValueError, RecursionError, OverflowError):
        raise DeskError("bad_result", "Incomplete or invalid fixture result.") from None


class Value(Input):
    nonce: Token
    value: int


def compare(raw, nonce, expected):
    value = strict(raw, Value)
    require(value.nonce == nonce and -(2**31) <= value.value < 2**31, "bad_result")
    return value.value == expected


def coverage(baseline, stage):
    expected = dict(baseline, executed=IDS, completed=IDS, counts=[len(IDS)] * 4, errors=[])
    require(encode(stage) == encode(expected), "coverage")


def verify(candidate, baseline, fixed, run):
    """Each call gets one input in its own PID namespace. No test IDs or answers."""
    stages = {}
    report = dict(status="hold", stages=stages, omissions=[], findings=[],
                  limitation="Two external integer assertions. Negative inputs require review.")
    for name, program, expected_failures in (
            ("base", BASE, ["positive"]), ("good", GOOD, []), ("bad", BAD, IDS),
            ("candidate", candidate, None)):
        stage = dict(baseline, executed=[], completed=[], errors=[], counts=[len(IDS), len(IDS), 0, 0])
        failures = []
        stages[name] = dict(coverage=stage, failures=failures, samples=[])
        for case, x, expected in CASES:
            nonce = uuid4().hex
            raw, sample = run(program, encode(dict(nonce=nonce, x=x)).encode() + b"\n", fixed.runtime)
            require(sample["exited"] is True, "death_unknown")
            stages[name]["samples"].append(sample)
            stage["executed"].append(case)
            stage["counts"][2] += 1
            try:
                require(not sample["problem"], sample["problem"] or "execution")
                if not compare(raw, nonce, expected):
                    failures.append(case)
            except DeskError as exc:
                stage["errors"].append(exc.code)
                report["omissions"] = [c for c in IDS if c not in stage["completed"]]
                return report
            stage["completed"].append(case)
            stage["counts"][3] += 1
        coverage(baseline, stage)
        if expected_failures is not None and failures != expected_failures:
            report["omissions"] = ["control_mismatch"]
            return report
        if name == "bad":
            report["baseline"] = digest([baseline, fixed.model_dump(), stages])
    report["status"] = "failed" if failures else "pass"
    if failures:
        # A single validated issue groups the failing external assertions.
        finding = dict(id="magnitude", severity="major", evidence=sha(candidate),
                       reproduction=failures, correction="Return twice the magnitude.")
        # A failed assertion locates a test case. Only the exact baseline
        # template with its known failure also identifies a source statement.
        if candidate == BASE and failures == ["positive"]:
            finding.update(path=TASK, line=candidate.splitlines().index(b"value = x") + 1)
        report["findings"] = [finding]
    return report
