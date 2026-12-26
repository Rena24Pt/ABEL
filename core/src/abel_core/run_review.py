"""Fixed role views and a deliberately narrow synthetic reviewer for the magnitude task."""

import difflib
import json
from dataclasses import replace
from typing import Literal

from pydantic import Field

from abel_core.outgoing import find_secrets
from abel_core.run_checks import CRITERIA, GOOD, IDS, PARTIAL, TASK, strict
from abel_core.run_delivery import Recipient
from abel_core.run_inputs import Input, Token
from abel_core.run_state import digest, encode, require
from abel_core.run_storage import sha

WORKER = Recipient(role="worker", identity="private_worker", destination="edits",
                   channel="structured", budget=81920)
REVIEWER = Recipient(role="reviewer", identity="private_reviewer", destination="fresh_review",
                     channel="structured", budget=81920)
VERIFIER = Recipient(role="verifier", identity="local_checks", destination="offline",
                     channel="structured", budget=81920)
TARGET = dict(verify=VERIFIER, review=REVIEWER, correct=WORKER)


def identity(routes, kind):
    """No alias table, impersonation, mode switch, resumed thread or caller-selected destination."""
    require(set(routes) == {"worker", "reviewer"}, "identity")
    for role, mode, target in (("worker", "app", WORKER), ("reviewer", "headless", REVIEWER)):
        route = routes.get(role)
        require(route and route.profile.model_dump() == dict(
            role=role, provider="synthetic", account=target.identity, model="private_model",
            effort="fixed", mode=mode, version="fixture_1"), "identity")
    return TARGET[kind]


def packet(original, pins, prior, passed, issues):
    kind = pins["kind"]
    require(original.binding["selection"]["recipient"] == TARGET[kind].model_dump(), "identity")
    files = {path: data.decode() for path, data in original.files.items()}
    text = files["work/task.py"]
    require(0 < len(text.encode()) <= 8192 and len(text.splitlines()) <= 128, "packet_refused")
    view = dict(criteria=CRITERIA, binding=digest(pins), history=pins["job"], source=sha(text.encode()))
    if kind == "review":
        require(passed and passed["status"] == "pass", "unverified")
        observed = passed["stages"]["candidate"]
        coverage = {k: observed["coverage"][k] for k in (
            "collected", "selected", "executed", "completed", "counts", "skips", "xfails")}
        view.update(prior=prior, results=dict(coverage=coverage, failures=observed["failures"],
                                            status="pass"),
                    diff="".join(difflib.unified_diff(files["base/task.py"].splitlines(True),
                                                      text.splitlines(True), "base/task.py", "work/task.py")))
    elif kind == "correct":
        require(issues and len(issues) <= 16, "missing_finding")
        view["findings"] = issues
    require(all(len(encode(f).encode()) <= 512 and not find_secrets(encode(f))
                for f in [*prior, *issues]), "packet_refused")
    brief = encode(view)
    wire = encode(dict(brief=view, files=files)).encode() + b"\n"
    require(len(brief.encode()) <= 16384 and len(encode(files).encode()) <= 65536
            and len(wire) <= TARGET[kind].budget and not find_secrets(brief)
            and not find_secrets(wire.decode()), "packet_refused")
    return replace(original, brief=brief, wire=wire, binding=dict(original.binding, job=pins, wire=sha(wire)))


# Tool-free, fresh programs. They see only the exact packet on stdin. The reviewer
# reads source as data and has no import or evaluation path for the candidate.
_READ = b"""import json
wire = json.loads(input())
b = wire["brief"]
text = wire["files"]["work/task.py"]
"""
REVIEW = _READ + b'''lines = text.splitlines()
partial = "value = 2 * x" in lines
complete = "value = 2 * abs(x)" in lines
issues = []
if partial:
    issues.append(dict(id="negative", severity="major", path="task.py",
                       line=lines.index("value = 2 * x")+1, evidence=b["source"],
                       reproduction=["negative"], correction="Use the magnitude for negative inputs."))
verdict = "changes" if issues else "clean" if complete else "inconclusive"
print(json.dumps(dict(binding=b["binding"], history=b["history"], reviewer="private_reviewer",
                      verdict=verdict, covered=["task.py"], omissions=[] if partial or complete else ["negative"],
                      findings=issues, dispositions=[dict(id=f["id"], state="open" if
                      f["id"]=="negative" and partial else "fixed") for f in b["prior"]])))
'''
WORK = _READ + ('''change = %r if b["findings"][0]["id"] == "magnitude" else %r
print(json.dumps(dict(binding=b["binding"], preimage=b["source"], replacement=change)))
''' % (PARTIAL.decode(), GOOD.decode())).encode()


class Edit(Input):
    binding: Token
    preimage: Token
    replacement: str = Field(max_length=8192)


class Finding(Input):
    id: Literal["negative"]
    severity: Literal["major"]
    path: Literal["task.py"]
    line: int = Field(ge=1, le=128)
    evidence: Token
    reproduction: list[Literal["negative"]] = Field(min_length=1, max_length=1)
    correction: Literal["Use the magnitude for negative inputs."]


class Disposition(Input):
    id: Literal["magnitude", "negative"]
    state: Literal["fixed", "open", "disputed"]


class Verdict(Input):
    binding: Token
    history: int
    reviewer: Literal["private_reviewer"]
    verdict: Literal["clean", "changes", "inconclusive", "disputed"]
    covered: list[Literal["task.py"]]
    omissions: list[Token] = Field(max_length=16)
    findings: list[Finding] = Field(max_length=16)
    dispositions: list[Disposition] = Field(max_length=16)


def parse_review(raw, wire):
    brief = json.loads(wire)["brief"]
    source = json.loads(wire)["files"]["work/task.py"].encode()
    v = strict(raw, Verdict)
    require(v.binding == brief["binding"] and v.history == brief["history"] and v.covered == [TASK]
            and brief["source"] == sha(source) and brief["results"]["coverage"]["completed"] == IDS,
            "wrong_review")
    require(len({f.id for f in v.findings}) == len(v.findings)
            and [d.id for d in v.dispositions] == [f["id"] for f in brief["prior"]], "partial_review")
    for f in v.findings:
        require(len(encode(f.model_dump()).encode()) <= 512 and f.evidence == sha(source)
                and f.line <= len(source.splitlines()) and source.splitlines()[f.line-1] == b"value = 2 * x"
                and source == PARTIAL, "bad_reference")
    if v.omissions or v.verdict in ("inconclusive", "disputed") or any(
            d.state == "disputed" for d in v.dispositions):
        return dict(status="human", account=v.model_dump())
    require(all((d.state == "open") == any(f.id == d.id for f in v.findings)
                for d in v.dispositions), "partial_review")
    # This fixture knows the two complete source forms its static reviewer
    # understands. An unexplained implementation needs a human.
    require((v.verdict == "changes" and v.findings and source == PARTIAL)
            or (v.verdict == "clean" and not v.findings and source == GOOD), "unproven_review")
    return dict(status=v.verdict, findings=[f.model_dump() for f in v.findings], account=v.model_dump())


def parse_edit(raw, wire):
    brief = json.loads(wire)["brief"]
    edit = strict(raw, Edit)
    data = edit.replacement.encode()
    require(edit.binding == brief["binding"] and edit.preimage == brief["source"]
            and data in (PARTIAL, GOOD), "bad_edit")
    return data
