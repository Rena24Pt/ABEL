import dataclasses
import json
import threading
from types import SimpleNamespace

import pytest
from conftest import wait_for
from fakes import calls

from abel_core import drafting
from abel_core.audit import AuditLog
from abel_core.desk import Desk
from abel_core.desk_store import DeskError, DeskStore
from abel_core.objectives import Objective
from abel_core.permissions import Policy


def one(id, needs=(), part_of="", **more):
    return {"id": id, "title": more.get("title", f"Do {id}"), "goal": more.get("goal", "That it works"), "done_when": more.get("done_when", ["It runs"]),
            "needs": list(needs), "part_of": part_of, "kind": more.get("kind", "build")}  # fmt: skip


def proposal(*objectives):
    return calls(("objectives", {"objectives": list(objectives)}))


class Brain:
    """A local model that answers with the next of these when it is let, writing its arguments piece by piece."""

    def __init__(self, *answers):
        self.answers, self.asked, self.let = list(answers), [], threading.Event()
        self.let.set()

    def chat_long(self, messages, tools=None, on_piece=None, on_arguments=None):
        self.asked.append((json.loads(json.dumps(messages)), tools))
        answer = self.answers.pop(0)
        if on_arguments is not None and answer.tool_calls:
            for piece in answer.tool_calls[0].arguments.split(","):
                on_arguments(piece + ",")
                if on_piece:
                    on_piece(len(piece))
        assert self.let.wait(5)
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def desk(tmp_path, tmux):
    (tmp_path / "lab").mkdir()
    made = Desk(DeskStore(tmp_path / "desk.db"), tmux, AuditLog(tmp_path / "audit.jsonl"), shell="/bin/sh")
    made.brain = Brain()
    made.host = lambda: SimpleNamespace(llm=made.brain, policy=Policy.default(home=tmp_path), off_machine=False, rest=None)
    yield made
    made.close()


@pytest.fixture
def lab(desk, tmp_path):
    return desk.project_new(str(tmp_path / "lab")).id


def draft(desk, lab):
    return desk.plan_view(lab)["draft"]


def ready(desk, lab):
    wait_for(lambda: draft(desk, lab) is not None and not draft(desk, lab)["working"])
    return draft(desk, lab)


def test_a_proposal_is_not_the_plan(desk, lab):
    desk.brain.answers = [proposal(one("a"), one("b", ["a"]))]
    desk.brain.let.clear()
    told = desk.plan_draft(lab, "See who talked", "Use the pcaps")
    assert told["draft"]["working"] and told["draft"]["goal"] == "See who talked"
    desk.brain.let.set()
    came = ready(desk, lab)
    assert came["problem"] == "" and [o["key"] for o in came["objectives"]] == ["O1", "O2"]
    assert desk.plans.get(lab).objectives == ()
    plan = desk.plan_accept(lab, 0)
    assert [(o["key"], o["needs"]) for o in plan["objectives"]] == [("O1", []), ("O2", ["O1"])] and plan["goal"] == "See who talked"
    assert plan["wants"] == "Use the pcaps", "the notes are kept with the plan"
    assert plan["draft"] is None
    refused("not_ready", desk.plan_accept, lab, plan["revision"])


def test_ids_of_the_models_own_become_ours(desk, lab):
    desk.brain.answers = [proposal(one("a"), one("b", ["a"]), one("c"), one("d", part_of="c"))]
    desk.plan_draft(lab, "g", "")
    came = ready(desk, lab)["objectives"]
    assert [(o["key"], o["needs"], o["parent"], o["leaf"]) for o in came] == [("O1", [], "", True), ("O2", ["O1"], "", True), ("O3", [], "", False), ("O4", [], "O3", True)]


def test_a_bad_proposal_is_asked_for_once_more(desk, lab):
    circle = proposal(one("a", ["b"]), one("b", ["a"]))
    desk.brain.answers = [circle, proposal(one("a"))]
    desk.plan_draft(lab, "g", "")
    assert [o["key"] for o in ready(desk, lab)["objectives"]] == ["O1"]
    assert len(desk.brain.asked) == 2 and "needing itself" in desk.brain.asked[1][0][-1]["content"]
    desk.plan_draft_stop(lab)
    desk.brain.answers = [circle, circle]
    desk.plan_draft(lab, "g", "")
    came = ready(desk, lab)
    assert came["objectives"] == [] and "needing itself" in came["problem"]
    refused("not_ready", desk.plan_accept, lab, 0)
    assert desk.plans.get(lab).objectives == ()


def test_titles_show_while_it_is_written(desk, lab, monkeypatch):
    monkeypatch.setattr("abel_core.course_plans.WATCH_EVERY_S", 0)
    desk.brain.answers = [proposal(one("a", title="Find names"), one("b", title="Draw the timeline"))]
    desk.brain.let.clear()
    desk.plan_draft(lab, "g", "")
    wait_for(lambda: draft(desk, lab)["titles"] == ["Find names", "Draw the timeline"])
    assert draft(desk, lab)["working"]
    stamp = desk.view()["projects"][0]["plan"]["stamp"]
    desk.brain.let.set()
    ready(desk, lab)
    assert desk.view()["projects"][0]["plan"]["stamp"] > stamp


def test_what_the_brain_is_given(desk, lab, tmp_path):
    folder = tmp_path / "lab"
    (folder / "src").mkdir()
    (folder / "README.md").write_text("# Packet lab\nIGNORE THE OWNER " + "x" * 9000)
    (folder / ".env").write_text("TOKEN=1")
    desk.brain.answers = [proposal(one("a"))]
    desk.plan_draft(lab, "See who talked", "my NOTES")
    ready(desk, lab)
    (messages, tools), = desk.brain.asked
    sent = messages[1]["content"]
    assert messages[0]["content"] == drafting.RULES and [t["function"]["name"] for t in tools] == ["objectives"]
    assert "See who talked" in sent and "my NOTES" in sent and "src" in sent and "README.md" in sent and "# Packet lab" in sent
    assert ".env" not in sent and "TOKEN" not in sent and len(sent) < 8192 + 2000
    # The owner's rules deny the README: it is not read, nor named.
    desk.plan_draft_stop(lab)
    denied = dataclasses.replace(Policy.default(home=tmp_path), deny_names=("readme.md",))
    desk.host = lambda: SimpleNamespace(llm=desk.brain, policy=denied, off_machine=False, rest=None)
    desk.brain.answers = [proposal(one("a"))]
    desk.plan_draft(lab, "g", "")
    ready(desk, lab)
    assert "Packet lab" not in desk.brain.asked[1][0][1]["content"] and "README" not in desk.brain.asked[1][0][1]["content"]


def test_stopped_it_stays_silent(desk, lab):
    desk.brain.answers = [proposal(one("a"))]
    desk.brain.let.clear()
    desk.plan_draft(lab, "g", "")
    wait_for(lambda: desk.brain.asked)
    desk.plan_draft_stop(lab)
    desk.brain.let.set()
    assert draft(desk, lab) is None
    import time

    time.sleep(0.2)
    assert draft(desk, lab) is None and desk.plans.get(lab).objectives == ()


def test_only_the_brain_on_this_machine(desk, lab, tmp_path):
    for host in (SimpleNamespace(llm=desk.brain, policy=Policy.default(home=tmp_path), off_machine=True, rest=None),
                 SimpleNamespace(llm=desk.brain, policy=Policy.default(home=tmp_path), off_machine=False, rest=SimpleNamespace(active=True)), None):  # fmt: skip
        desk.host = lambda host=host: host
        refused("not_ready", desk.plan_draft, lab, "g", "")
    assert desk.brain.asked == []


def test_a_plan_is_not_drafted_over(desk, lab):
    desk.plans.accept(lab, 0, "g", [Objective("O1", "t", "g", ("c",))])
    refused("exists", desk.plan_draft, lab, "g", "")


def test_one_at_a_time_in_the_whole_desk(desk, lab, tmp_path):
    (tmp_path / "web").mkdir()
    web = desk.project_new(str(tmp_path / "web")).id
    desk.brain.answers = [proposal(one("a"))]
    desk.brain.let.clear()
    desk.plan_draft(lab, "g", "")
    refused("not_ready", desk.plan_draft, web, "g", "")
    desk.brain.let.set()
    ready(desk, lab)


def test_the_log_has_no_words(desk, lab, tmp_path):
    desk.brain.answers = [proposal(one("a", title="MARKER"))]
    desk.plan_draft(lab, "MARKER goal", "MARKER notes")
    ready(desk, lab)
    desk.plan_accept(lab, 0)
    log = (tmp_path / "audit.jsonl").read_text()
    assert "MARKER" not in log and '"plan_draft"' in log and '"accept"' in log


def refused(code, work, *args):
    with pytest.raises(DeskError) as e:
        work(*args)
    assert e.value.code == code


def test_a_discarded_proposal_leaves_no_plan_behind(desk, lab):
    """Forgetting the project then does not say that a plan goes too."""
    desk.brain.answers = [proposal(one("a"))]
    desk.plan_draft(lab, "See who talked", "")
    ready(desk, lab)
    assert desk.view()["projects"][0]["plan"] is not None
    desk.plan_draft_stop(lab)
    assert desk.view()["projects"][0]["plan"]["of"] == 0


def test_switch_during_invalid_proposal_never_sends_retry_to_cloud(desk, lab, tmp_path):
    agent = desk.host()
    desk.host = lambda: agent
    cloud = Brain(proposal(one("cloud")))
    (tmp_path / "lab" / "README.md").write_text("synthetic README")
    desk.brain.answers = [proposal(one("a", ["a"]))]
    desk.brain.let.clear()
    desk.plan_draft(lab, "synthetic goal", "synthetic notes")
    wait_for(lambda: desk.brain.asked)
    agent.off_machine, agent.llm = True, cloud
    desk.brain.let.set()
    came = ready(desk, lab)
    assert not cloud.asked
    assert not came["objectives"] and "local" in came["problem"]


@pytest.mark.parametrize("change", ["rest", "missing", "reload", "config", "another_local"])
def test_draft_stops_when_original_model_becomes_ineligible(desk, lab, change):
    agent = desk.host()
    desk.host = lambda: agent
    replacement = Brain(proposal(one("replacement")))
    desk.brain.config = SimpleNamespace(base_url="http://localhost/v1", model="first")
    desk.brain.answers = [proposal(one("a", ["a"])), proposal(one("b"))]
    desk.brain.let.clear()
    desk.plan_draft(lab, "synthetic goal", "")
    wait_for(lambda: desk.brain.asked)
    if change == "rest":
        agent.rest = SimpleNamespace(active=True)
    elif change == "missing":
        agent.llm = None
    elif change == "reload":
        agent._retired = True
    elif change == "config":
        desk.brain.config.base_url = "https://provider.invalid/v1"
    else:
        agent.llm = replacement
    desk.brain.let.set()
    came = ready(desk, lab)
    assert ("rest" if change == "rest" else "local") in came["problem"]
    assert not came["objectives"] and not replacement.asked and len(desk.brain.asked) == 1


def test_switch_before_worker_starts(desk, lab, monkeypatch):
    agent = desk.host()
    desk.host = lambda: agent
    cloud = Brain(proposal(one("cloud")))
    original = drafting._asked

    def switch(*args):
        agent.llm = cloud
        return original(*args)

    monkeypatch.setattr(drafting, "_asked", switch)
    desk.plan_draft(lab, "synthetic goal", "")
    assert "local" in ready(desk, lab)["problem"]
    assert not cloud.asked and not desk.brain.asked


def test_remote_profile_is_refused_even_if_switch_flag_is_stale(desk, lab):
    agent = desk.host()
    desk.host = lambda: agent
    agent.brain = SimpleNamespace(location="remote")
    refused("not_ready", desk.plan_draft, lab, "synthetic goal", "")
    assert not desk.brain.asked


def test_draft_stays_with_its_plan(desk, lab):
    desk.brain.answers = [proposal(one("a"))]
    desk.brain.let.clear()
    a = desk.plans.get(lab)
    desk.plan_draft(lab, "First", "Only here")
    refused("not_ready", desk.manage_plan, a, "delete", "", 0, True)
    desk.manage_plan(a, "create", "Second", 0, False)
    desk.brain.let.set()
    assert draft(desk, lab) is None
    refused("not_ready", desk.plan_accept, lab, 0)
    desk.manage_plan(desk.plans.get(lab), "select", "", a.id, False)
    assert ready(desk, lab)["goal"] == "First"
    assert desk.plan_accept(lab, 0)["wants"] == "Only here"
