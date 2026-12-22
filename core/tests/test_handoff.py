import dataclasses
import subprocess
import threading
from pathlib import Path

import pytest
from adapter_lab import adapter, peer  # noqa: F401
from conftest import wait_for
from test_agents import desk, home, lab, log, one, started  # noqa: F401
from test_desk import audit, events, refused, rows  # noqa: F401
from test_worktrees import commit, git

from abel_core import handoff, objectives
from abel_core.desk import Desk
from abel_core.desk_store import DeskError, DeskStore
from abel_core.objectives import Objective, Plan
from abel_core.tmux import Late

START, END = b"\x1b[200~", b"\x1b[201~"


def objective(key, title="Do it", needs=(), **more):
    return Objective(key, title, more.pop("goal", "That it works."), more.pop("done_when", ("it runs",)), tuple(needs), **more)


@pytest.fixture
def plan():
    return Plan(1, "See who talked to whom in a capture", 6, (
        objective("O3", "Find names in DNS and TLS", status="done", branch="abel/packet-lab-names"),
        objective("O5", "Draw the timeline", ("O3",), goal="One bar for each flow, in the order the flows began.",
                  done_when=("every flow of a sample capture has one bar", "the names found in O3 label the bars")),
    ), 9)  # fmt: skip


def test_the_brief_is_whole(plan):
    assert handoff.brief(plan, "O5") == (
        "Objective O5: Draw the timeline\n\n"
        "One bar for each flow, in the order the flows began.\n\n"
        "It is done when:\n"
        "- every flow of a sample capture has one bar\n"
        "- the names found in O3 label the bars\n\n"
        "Done before this:\n"
        "- O3 Find names in DNS and TLS (branch abel/packet-lab-names)\n\n"
        "It is a part of this goal: See who talked to whom in a capture\n\n" + handoff.WINDOWS
    )
    wanted = handoff.brief(dataclasses.replace(plan, wants="Only Python.\nNo cloud."), "O5")
    assert wanted.endswith("It is a part of this goal: See who talked to whom in a capture\n\nWhat the owner wants for the whole project:\nOnly Python.\nNo cloud.\n\n" + handoff.WINDOWS)
    bare = dataclasses.replace(plan, goal="", objectives=(objective("O1", "Alone", goal=""),))
    assert handoff.brief(bare, "O1") == "Objective O1: Alone\n\nIt is done when:\n- it runs\n\n" + handoff.WINDOWS


def test_a_brief_says_where_windows_go(plan):
    assert handoff.WINDOWS == (
        "Windows you open appear on a screen of your own, not on the user's. To look at one, take a picture with grim (it sees only "
        "your screen). For a web page, use a headless browser. Start your own copy of a browser or app (its own profile in a "
        "temporary folder), never one that is already running."
    )
    assert handoff.brief(plan, "O5").endswith("\n\n" + handoff.WINDOWS)


@pytest.fixture
def two(desk, lab):  # noqa: F811
    """O1, and O2 that needs it."""
    return desk.plans.accept(lab, 0, "Names", [objective("O1", "Find names"), objective("O2", "Draw", ("O1",))])


def card(desk, lab, key="O1"):  # noqa: F811
    return desk.handoff_card(lab, key)


def go(desk, lab, key="O1", **more):  # noqa: F811
    plan = desk.plans.get(lab)
    asked = {"revision": plan.revision, "text": handoff.brief(plan, key), "agent": "claude", "place": "worktree"} | more
    return desk.handoff(lab, key, **asked)


def test_handed_over_it_is_in_progress_and_tied(desk, lab, two, log, audit):  # noqa: F811
    told = card(desk, lab)
    assert told["type"] == "handoff" and told["brief"] == handoff.brief(two, "O1") and [c["ok"] for c in told["checks"]] == [True] * 4
    assert told["starts"][0]["branch"] == "" and told["agents"][0]["why"] == ""
    handed = go(desk, lab)
    assert (handed["type"], handed["key"], handed["sent"]) == ("handed", "O1", True)
    assert started(log)["arguments"] == [handoff.brief(two, "O1")]
    o = desk.plans.get(lab).objectives[0]
    assert (o.status, o.terminal, o.branch, o.handed) == ("in-progress", handed["terminal"], rows(desk)[handed["terminal"]]["branch"], two.revision)
    assert o.branch.endswith("o1-find-names") and rows(desk)[o.terminal]["title"] == "Claude Code 1"
    logged = [e for e in events(audit) if e["event"] == "handoff"]
    assert logged == [dict(logged[0], project=lab, objective="O1", terminal=o.terminal, characters=len(handoff.brief(two, "O1")))]
    assert "Find names" not in audit.path.read_text()


def test_the_first_failure_is_what_is_read(desk, lab, two, home):  # noqa: F811
    refused("old_plan", go, desk, lab, "O2", revision=0, agent="gone", place="folder")
    desk.plans.save(lab, two.revision, objective("", "A part", parent="O2"))
    refused("bad_status", go, desk, lab, "O2", agent="gone")
    refused("not_ready", go, desk, lab, "O3", agent="gone")  # it waits for O1, through its whole
    desk.plans.save(lab, desk.plans.get(lab).revision, dataclasses.replace(desk.plans.get(lab).objectives[0], agent="codex"))
    assert "It waits for O1" in refused("not_ready", go, desk, lab, "O3", agent="claude")
    assert "codex" in refused("denied", go, desk, lab, "O1", agent="claude")
    for _ in range(3):
        desk.agent_start(lab, "codex", "worktree")
    refused("full", go, desk, lab, "O1", agent="codex", place="folder")


def test_busy_folder_and_a_kind_not_listed(desk, lab, two):  # noqa: F811
    desk.agent_start(lab, "codex", "folder")
    refused("busy_folder", go, desk, lab, place="folder")
    desk._kinds = lambda kinds=desk._kinds(): kinds | {"claude": dataclasses.replace(kinds["claude"], kinds=("review",))}
    assert "build" in refused("denied", go, desk, lab, place="folder")
    assert "build" in card(desk, lab)["agents"][0]["why"]


@pytest.mark.parametrize("typed", ["claude", "Claude Code", "claude code"])
def test_an_agent_typed_by_its_name_is_that_agent(desk, lab, two, typed):  # noqa: F811
    """The form had a text field once: a name in it must not shut out the agent that was meant."""
    desk.plans.save(lab, desk.plans.get(lab).revision, dataclasses.replace(desk.plans.get(lab).objectives[0], agent=typed))
    assert [bool(one["why"]) for one in card(desk, lab)["agents"]][:2] == [False, True]
    assert go(desk, lab)["terminal"]


def test_two_yeses_start_one_agent(desk, lab, two, home):  # noqa: F811
    answers = []

    def yes():
        try:
            answers.append(go(desk, lab)["type"])
        except DeskError as exc:
            answers.append(exc.code)

    both = [threading.Thread(target=yes) for _ in range(2)]
    for thread in both:
        thread.start()
    for thread in both:
        thread.join()
    assert sorted(answers) == ["handed", "not_ready"]
    assert len(rows(desk)) == 1 and len(git(home / "lab", "branch", "--list", "abel/*").splitlines()) == 1


def test_a_start_that_fails_frees_it(desk, lab, two, home, monkeypatch):  # noqa: F811
    monkeypatch.setattr(desk, "_start", lambda *a, **k: (_ for _ in ()).throw(DeskError("failed", "tmux said no")))
    refused("failed", go, desk, lab)
    o = desk.plans.get(lab).objectives[0]
    assert (o.status, o.terminal, o.branch) == ("pending", "", "")
    assert not rows(desk) and not git(home / "lab", "branch", "--list", "abel/*") and not list((desk.trees.base).glob("*"))


def test_a_late_start_stays_tied(desk, lab, two, monkeypatch):  # noqa: F811
    monkeypatch.setattr(desk, "_start", lambda *a, **k: (_ for _ in ()).throw(Late("no_tmux", "late")))
    refused("no_tmux", go, desk, lab)
    o = desk.plans.get(lab).objectives[0]
    assert o.status == "in-progress" and o.terminal in rows(desk)


def finish_on_a_branch(desk, lab, home, key="O1", name="abel/o1"):  # noqa: F811
    git(home / "lab", "branch", name)
    tree = home / f"tree-{key}"
    git(home / "lab", "worktree", "add", "-q", str(tree), name)
    (tree / f"{key}.txt").write_text("made\n")
    commit(tree)
    plan = desk.plans.get(lab)
    desk.plans.claim(lab, plan.revision, key)
    desk.plans.tie(lab, key, "", name, claim_id=desk.plans.get(lab).stamp)
    desk.plans.status(lab, key, "done")
    return tree


def test_it_starts_from_the_work_it_builds_on(desk, lab, two, home, log):  # noqa: F811
    finish_on_a_branch(desk, lab, home)
    told = card(desk, lab, "O2")
    assert [s["branch"] for s in told["starts"]] == ["abel/o1", ""]
    git(home / "lab", "merge", "-q", "abel/o1")
    assert [s["branch"] for s in card(desk, lab, "O2")["starts"]] == [""]
    git(home / "lab", "reset", "-q", "--hard", "HEAD~1")
    handed = go(desk, lab, "O2", start="abel/o1")
    assert (Path(desk.store.terminal(handed["terminal"]).folder) / "O1.txt").exists()


def test_two_branches_not_merged_are_said(desk, lab, home):  # noqa: F811
    desk.plans.accept(lab, 0, "g", [objective("O1"), objective("O2"), objective("O3", needs=("O1", "O2"))])
    finish_on_a_branch(desk, lab, home, "O1", "abel/o1")
    tree = finish_on_a_branch(desk, lab, home, "O2", "abel/o2")
    (tree / "loose").write_text("x")
    told = card(desk, lab, "O3")
    assert [s["branch"] for s in told["starts"]] == ["", "abel/o1", "abel/o2"]
    assert any("O1 and O2 are not merged" in note for note in told["notes"])


def test_a_start_must_be_one_that_was_offered(desk, lab, two, home, monkeypatch):  # noqa: F811
    (home / "other").mkdir()
    git(home / "other", "init", "-q", "-b", "elsewhere")
    calls = []
    real = subprocess.run
    monkeypatch.setattr(subprocess, "run", lambda argv, *a, **k: (calls.append(argv), real(argv, *a, **k))[1])
    for start in ("--orphan", "elsewhere", "main"):
        calls.clear()
        refused("bad_message", go, desk, lab, start=start)
        assert not any("worktree" in argv for argv in calls)


def test_a_running_agent_takes_the_next_one(desk, lab, two, one, log):  # noqa: F811
    one("working")
    one("done")
    wait_for(lambda: desk.tmux.takes_a_block(one.name))
    running = card(desk, lab)["running"]
    assert running == [{"terminal": one.name, "title": "Claude Code 1", "why": ""}]
    handed = go(desk, lab, terminal=one.name)
    assert (handed["terminal"], handed["sent"]) == (one.name, True)
    brief = handoff.brief(two, "O1").encode()
    wait_for(lambda: b"".join(p for p in log() if isinstance(p, bytes)).endswith(b"\r"))
    assert b"".join(p for p in log() if isinstance(p, bytes)) == START + brief + END + b"\r"
    o = desk.plans.get(lab).objectives[0]
    assert (o.status, o.terminal) == ("in-progress", one.name)
    one("working")
    one("done")
    desk.plans.save(lab, desk.plans.get(lab).revision, objective("", "Another"))
    assert card(desk, lab, "O3")["running"][0]["why"]
    refused("not_ready", go, desk, lab, "O3", terminal=one.name)


def test_not_sent_is_said_and_stays_taken(desk, lab, two, one, monkeypatch):  # noqa: F811
    one("working")
    one("done")
    wait_for(lambda: desk.tmux.takes_a_block(one.name))
    paste = desk.tmux.paste
    monkeypatch.setattr(desk.tmux, "paste", lambda *a: (paste(*a), one("waiting")))
    handed = go(desk, lab, terminal=one.name)
    assert handed["sent"] is False and "not sent" in handed["why"]
    assert desk.plans.get(lab).objectives[0].status == "in-progress"


def test_a_half_typed_line_frees_it(desk, lab, two, one):  # noqa: F811
    one("working")
    one("done")
    wait_for(lambda: desk.tmux.takes_a_block(one.name))
    desk.states.typed(one.name)
    refused("half_typed", go, desk, lab, terminal=one.name)
    assert desk.plans.get(lab).objectives[0].status == "pending"


def test_the_core_stopped_in_between(desk, lab, two, tmp_path, tmux, audit):  # noqa: F811
    desk.plans.claim(lab, two.revision, "O1", "t9")
    again = Desk(DeskStore(desk.store.path), tmux, audit, shell="/bin/sh", kinds=desk._kinds)
    try:
        told = again.plan_view(lab)["objectives"][0]
        assert (told["status"], told["there"]) == ("in-progress", False)
        again.objective_status(lab, "O1", "pending")
        assert again.plans.get(lab).objectives[0].terminal == ""
    finally:
        again.close()


def test_only_the_kinds_the_owner_listed(tmp_path):
    from abel_core import agents

    path = tmp_path / "agents.toml"
    path.write_text('[claude]\nkinds = ["review"]\n')
    assert agents.load(path)["claude"].kinds == ("review",) and agents.load(path)["codex"].kinds == agents.KINDS
    for wrong in ('kinds = ["dance"]', 'kinds = "review"', "kinds = []"):
        path.write_text(f"[claude]\n{wrong}\n")
        with pytest.raises(DeskError) as e:
            agents.load(path)
        assert e.value.code == "bad_agents"


def test_the_whole_way(desk, lab, two, log, home):  # noqa: F811
    """Handed over, it works, it asks, its turn ends; marked done, the next one is free and goes to the same agent."""
    assert [c["ok"] for c in card(desk, lab, "O2")["checks"]] == [True, True, True, False]
    name = go(desk, lab, place="folder")["terminal"]
    started(log)
    for event, state in [("working", "working"), ("waiting", "waiting"), ("working", "working"), ("done", "done")]:
        desk.report(name, "claude-code", "s1", event)
        assert rows(desk)[name]["state"] == state
    assert rows(desk)[name]["objective"] == "O1"
    desk.objective_status(lab, "O1", "done")
    assert rows(desk)[name]["objective"] == ""
    told = card(desk, lab, "O2")
    assert [c["ok"] for c in told["checks"]] == [True] * 4 and told["running"] == [{"terminal": name, "title": "Claude Code 1", "why": ""}]
    wait_for(lambda: desk.tmux.takes_a_block(name))
    assert (go(desk, lab, "O2", terminal=name)["sent"], desk.plans.get(lab).objectives[1].terminal) == (True, name)


def _example(kind: str) -> dict:
    """The doc's example of a message, read as the window's tests read it."""
    import json

    text = (Path(__file__).parents[2] / "docs" / "ipc-protocol.md").read_text()
    return json.JSONDecoder().raw_decode(text[text.index('{"type": "' + kind + '"') :])[0]


def test_the_core_says_what_the_doc_says(desk, lab, two, home):  # noqa: F811
    told = card(desk, lab)
    assert set(told) == set(_example("handoff")) and told["key"] == "O1"
    plan = desk.plan_view(lab)
    assert set(plan) - {"draft", "moves"} == set(_example("oplan")) - {"draft", "moves"}
    assert set(plan["objectives"][0]) == set(_example("oplan")["objectives"][0])
    assert set(go(desk, lab, place="folder")) == set(_example("handed"))


def test_a_claim_on_its_way_reads_nobody_on_it(desk, lab, two):  # noqa: F811
    """The core stopped after the yes, before the new agent was tied: not "you are on it", and it can be taken back."""
    desk.plans.claim(lab, two.revision, "O1")
    told = desk.plan_view(lab)["objectives"][0]
    assert (told["status"], told["terminal"], told["there"]) == ("in-progress", objectives.STARTING, False)
    assert objectives.STARTING not in desk.plans.working()
    desk.objective_status(lab, "O1", "pending")
    assert desk.plans.get(lab).objectives[0].terminal == ""


def test_taken_back_while_it_starts(desk, lab, two, home, monkeypatch):  # noqa: F811
    """Taken back and handed to another while the first one's folder was made: the first does not start, and the second keeps it."""
    make = desk.trees.make

    def slow(*args, **kw):
        made = make(*args, **kw)
        desk.objective_status(lab, "O1", "pending")
        desk.plans.claim(lab, desk.plans.get(lab).revision, "O1", "t5")
        return made

    monkeypatch.setattr(desk.trees, "make", slow)
    refused("not_ready", go, desk, lab)
    o = desk.plans.get(lab).objectives[0]
    assert (o.status, o.terminal) == ("in-progress", "t5") and not rows(desk)
    assert not git(home / "lab", "branch", "--list", "abel/*")


def test_a_running_agent_keeps_its_branch(desk, lab, two, one):  # noqa: F811
    one("working")
    one("done")
    wait_for(lambda: desk.tmux.takes_a_block(one.name))
    desk.store._do(lambda db: db.execute("UPDATE terminals SET branch = 'abel/lab-claude-1' WHERE id = ?", (int(one.name[1:]),)))
    go(desk, lab, terminal=one.name)
    assert desk.plans.get(lab).objectives[0].branch == "abel/lab-claude-1"


def test_a_late_start_is_logged(desk, lab, two, audit, monkeypatch):  # noqa: F811
    monkeypatch.setattr(desk, "_start", lambda *a, **k: (_ for _ in ()).throw(Late("no_tmux", "late")))
    refused("no_tmux", go, desk, lab)
    logged = [e for e in events(audit) if e["event"] == "handoff"]
    assert [e["terminal"] for e in logged] == [desk.plans.get(lab).objectives[0].terminal]


def test_a_brief_too_long_to_start_with_says_so_and_stays_free(desk, lab, two, home):  # noqa: F811
    brief = "é" * 6500  # under 8,000 characters, over 12,000 bytes
    why = refused("bad_text", go, desk, lab, text=brief)
    assert "running agent" in why and "Start the agent" not in why
    assert desk.plans.get(lab).objectives[0].status == "pending"


def test_audit_failure_after_enter_keeps_claim(desk, lab, two, one, monkeypatch):
    from abel_core.audit import AuditError
    one("working")
    one("done")
    wait_for(lambda: desk.tmux.takes_a_block(one.name))
    record = desk.audit.log
    def fail_after_enter(event, **fields):
        if event == "compose_send":
            assert fields["sent"]
            raise AuditError("disk full")
        record(event, **fields)
    monkeypatch.setattr(desk.audit, "log", fail_after_enter)
    refused("io_error", go, desk, lab, terminal=one.name)
    assert desk.plans.get(lab).objectives[0].terminal == one.name


def test_two_plans_keep_their_own_agents(desk, lab, two, home):
    desk.plan_goal(lab, two.revision, "Goal", "First only")
    first = go(desk, lab)["terminal"]
    a = desk.plans.get(lab)
    desk.manage_plan(a, "duplicate", "Another", 0, False)
    desk.plan_goal(lab, 1, "Goal", "Second only")
    b = desk.plans.get(lab)
    assert "Second only" in card(desk, lab)["brief"] and "First only" not in card(desk, lab)["brief"]
    assert card(desk, lab)["running"] == []
    second = go(desk, lab)["terminal"]
    assert rows(desk)[first]["plan_id"] == a.id and rows(desk)[second]["plan_id"] == b.id
    assert rows(desk)[first]["branch"] != rows(desk)[second]["branch"]
    desk.manage_plan(desk.plans.get(lab), "select", "", a.id, False)
    assert desk.plans.get(lab) == a
    desk.objective_status(lab, "O1", "done")
    refused("still_running", desk.manage_plan, desk.plans.get(lab), "delete", "", 0, True)


def test_managed_frames_have_no_authority_over_an_existing_manual_claim(peer):
    from adapter_lab import wire

    fixture = peer(adapter())
    plans = objectives.Objectives(fixture.d)
    plan = plans.accept(1, 0, "Manual", [objective("O1")])
    before = plans.claim(1, plan.revision, "O1", "starting", "")
    t = fixture.turn()
    packet = fixture.packet(t, 1, "executing")
    packet.update(yes=True, status="done", objective="O1", dispatch=True)
    assert fixture.d.frame(t, wire(packet)).state == "unknown"
    assert plans.get(1) == before
    assert len(fixture.calls) == 2
    assert len([e for e in fixture.d.inspect(t.run)["events"] if e["kind"] == "decision"]) == 1
