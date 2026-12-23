"""Handing an objective of the plan to a coding agent: the card the owner reads, and their yes.

The brief is made from the plan alone and shown whole; the owner may edit it, and what they send goes through the
composer's checks. Every check is made again at the yes, and the first failure is what the owner reads: the plan
the card was made from, a leaf, waiting, what it needs done, the right agent, room, a free folder, and for a running
agent the composer's own. Then the objective is claimed (one transaction: two yeses start one agent) and the agent
started or given the text; a start that fails gives it back.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from abel_core.agents import MAX_FIRST
from abel_core.audit import AuditError
from abel_core.compose import checked
from abel_core.desk_store import DeskError, Terminal
from abel_core.objectives import STARTING, Objective, Plan, is_leaf, waits_for
from abel_core.tmux import Late

if TYPE_CHECKING:
    from abel_core.agents import AgentKind
    from abel_core.desk import Desk


def usable(folder: str) -> str:
    from abel_core.desk import usable as checked_folder  # noqa: PLC0415  (desk imports this module)

    return checked_folder(folder)


def _find(plan: Plan, key: str) -> Objective:
    found = next((o for o in plan.objectives if o.key == key), None)
    if found is None:
        raise DeskError("not_found", "There is no such objective in this plan.")
    return found


def _before(plan: Plan, o: Objective) -> list[Objective]:
    """What it builds on: its own needs, and its whole's."""
    keys = list(o.needs) + (list(_find(plan, o.parent).needs) if o.parent else [])
    return [_find(plan, key) for key in dict.fromkeys(keys)]


# Every brief ends with this: an agent ABEL starts draws on the agents' screen (agents_screen.py), never on the owner's.
WINDOWS = ("Windows you open appear on a screen of your own, not on the user's. To look at one, take a picture with grim (it sees only "
           "your screen). For a web page, use a headless browser. Start your own copy of a browser or app (its own profile in a "
           "temporary folder), never one that is already running.")  # fmt: skip


def brief(plan: Plan, key: str) -> str:
    """The text an agent is given, made from the plan alone."""
    o = _find(plan, key)
    parts = [f"Objective {o.key}: {o.title}"]
    if o.goal:
        parts.append(o.goal)
    parts.append("It is done when:\n" + "\n".join(f"- {check}" for check in o.done_when))
    done = _before(plan, o)
    if done:
        parts.append("Done before this:\n" + "\n".join(f"- {d.key} {d.title}" + (f" (branch {d.branch})" if d.branch else "") for d in done))
    if plan.goal:
        parts.append(f"It is a part of this goal: {plan.goal}")
    if plan.wants:
        parts.append(f"What the owner wants for the whole project:\n{plan.wants}")
    parts.append(WINDOWS)
    return "\n\n".join(parts)


def _kind_why(kind: AgentKind, o: Objective) -> str:
    if o.agent and o.agent.strip().casefold() not in (kind.key.casefold(), kind.name.casefold()):  # it was typed by hand once
        return f"{o.key} is for {o.agent}."
    if o.kind not in kind.kinds:
        return f"It is not given {o.kind} work (agents.toml)."
    if kind.prompt is None:
        return "It takes no first prompt."
    return ""


def _starts(desk: Desk, plan: Plan, o: Objective, folder: str) -> tuple[list[dict[str, str]], list[str]]:
    """Where a new branch may begin, and what the owner should know about it."""
    ground = desk.trees.ground(folder)
    here = {"branch": "", "says": ground.branch or ground.commit[:8] or "what is checked out"}
    behind = [d for d in _before(plan, o) if d.status == "done" and d.branch and not desk.trees.merged(folder, d.branch)]
    notes = []
    if len(behind) > 1:
        names = ", ".join(d.key for d in behind[:-1]) + f" and {behind[-1].key}"
        notes.append(f"{names} are not merged into it: what they made is missing from a new branch. Merge them first, or begin from one.")
    for d in behind:
        try:
            row = desk.store.terminal(d.terminal) if d.terminal else None
        except DeskError:
            row = None
        if row is not None and row.branch == d.branch and desk.trees.ground(row.folder).unsaved:
            notes.append(f"{d.key}'s folder has changes that are not committed; a new branch will not have them.")
    starts = [{"branch": d.branch, "says": f"{d.key}: {d.branch}"} for d in behind]
    return ([*starts, here] if len(behind) == 1 else [here, *starts]), notes


def _running(desk: Desk, plan: Plan, o: Objective, on: dict[str, str]) -> list[dict[str, str]]:
    found = []
    bindings = desk.plans.bindings()
    for row in desk.store.terminals(plan.project):
        if row.kind != "agent" or row.ended is not None or bindings.get(row.name, plan.id) != plan.id:
            continue
        kind = desk._kinds().get(row.agent)
        why = "It is no longer known." if kind is None else _kind_why(kind, o)
        if not why and row.name in on:
            why = f"It is on {on[row.name]}."
        if not why:
            why = desk.delivery_block(row)
        if not why and desk.states.of(row.name)[0] != "done":
            why = "It is not waiting for its next prompt."
        found.append({"terminal": row.name, "title": row.title, "why": why})
    return found


def card(desk: Desk, project: int, key: str) -> dict[str, Any]:
    plan = desk.plans.get(project)
    o = _find(plan, key)
    offered = desk.agent_card(project)
    for told in offered["agents"]:
        if not told["why"]:
            told["why"] = _kind_why(desk._kind(told["key"]), o)
    waits = waits_for(plan, key)
    starts, notes = _starts(desk, plan, o, offered["folder"])
    checks = [
        {"says": "The plan is as you see it.", "ok": True},
        {"says": "It has no parts." if is_leaf(plan, key) else "It has parts: hand one of them over.", "ok": is_leaf(plan, key)},
        {"says": "It waits to be done." if o.status == "pending" else f"It is {o.status}.", "ok": o.status == "pending"},
        {"says": "What it needs is done." if not waits else "It waits for " + ", ".join(w.key for w in waits) + ".", "ok": not waits},
    ]
    view = desk.plan_view(project, plan)
    return {**offered, "type": "handoff", "plan_id": plan.id, "stamp": view["stamp"], "key": key, "objective": next(one for one in view["objectives"] if one["key"] == key), "revision": plan.revision,
            "brief": brief(plan, key), "running": _running(desk, plan, o, desk.plans.working()), "starts": starts, "notes": notes, "checks": checks}  # fmt: skip


def hand(desk: Desk, project: int, key: str, revision: int, text: str, agent: str = "", place: str = "worktree", start: str = "", terminal: str = "",
         sure: bool = False, plan_id: int | None = None, stamp: int | None = None, seen: str = "") -> dict[str, Any]:  # fmt: skip
    """The owner's yes."""
    text = checked(text)
    if not terminal and len(text.encode()) > MAX_FIRST:
        raise DeskError("bad_text", f"A new agent is started with at most {MAX_FIRST:,} bytes, and this brief has {len(text.encode()):,}: shorten it, or hand it to a running agent.")
    if place not in ("worktree", "folder"):
        raise DeskError("bad_message", "A new agent works in a branch of its own or in the project's folder.")
    with desk._lock:
        plan = desk.plans.get(project)
        if (plan_id is not None and plan.id != plan_id) or (stamp is not None and plan.stamp + desk.drafts.moves(plan.id) != stamp) or revision != plan.revision:
            raise DeskError("old_plan", "The plan changed meanwhile. Look at it again.")
        o = _find(plan, key)
        if not is_leaf(plan, key):
            raise DeskError("bad_status", f"{key} has parts: hand one of them over.")
        if o.status != "pending":
            raise DeskError("not_ready", f"{key} is not waiting any more: it is {o.status}.")
        waits = waits_for(plan, key)
        if waits:
            raise DeskError("not_ready", "It waits for " + ", ".join(w.key for w in waits) + ".")
        desk._look()
        folder = usable(desk._project(project).folder)
        if terminal:
            row = desk.store.terminal(terminal)
            if row.kind != "agent" or row.project != project:
                raise DeskError("bad_message", "That terminal is no agent of this project.")
            kind = desk._kind(row.agent)
        else:
            kind = desk._kind(agent)
        why = _kind_why(kind, o)
        if why:
            raise DeskError("denied", why)
        desk._may_use(row.folder if terminal else folder, kind)
        if terminal:
            if why := desk.delivery_block(row):
                raise DeskError("not_ready", why)
            if row.ended is not None or desk.states.of(terminal)[0] != "done":
                raise DeskError("not_ready", "That agent is not waiting for its next prompt.")
            if terminal in desk.plans.working():
                raise DeskError("not_ready", f"It is on {desk.plans.working()[terminal]} still.")
        else:
            desk.store.room("agent")
            if place == "folder":
                desk._alone_in(folder)
                if start:
                    raise DeskError("bad_message", "Only a branch of its own begins from another branch.")
            elif start not in [s["branch"] for s in _starts(desk, plan, o, folder)[0]]:
                raise DeskError("bad_message", "A new branch begins only where the card offered.")
        plans = desk.plans.at(plan.id)
        claimed = desk.plans.at(plan.id, plan.stamp).claim(project, revision, key, terminal or STARTING, row.branch if terminal else "")
    claim_id = claimed.stamp
    sent, why, tied = True, "", []
    try:
        if terminal:
            with desk._lock:
                current = _find(plans.get(project), key)
                if current.claim_id != claim_id or current.status != "in-progress":
                    raise DeskError("not_ready", "The assignment changed before it could be sent.")
                answer = desk.compose_send(terminal, text, sure)
            sent, why = answer["sent"], answer["why"]
        else:

            def tie(row: Terminal) -> None:
                plans.tie(project, key, row.name, row.branch, claim_id=claim_id)
                tied.append(row.name)

            terminal = desk.agent_start(project, kind.key, place, text, title=f"p{plan.id} {key} {o.title}", start=start, tie=tie, seen=seen).name
    except Late:
        try:
            desk.audit.log("handoff", project=project, plan=plan.id, objective=key, terminal=terminal or (tied[0] if tied else ""), characters=len(text))
        except AuditError:
            pass  # preserve the uncertain dispatch error
        desk.changed()
        raise  # its row stays, and so does the tie: the next look says whether it runs
    except BaseException:
        plans.release(project, key, terminal or STARTING, *tied, claim_id=claim_id)
        desk.changed()
        raise
    desk.audit.log("handoff", project=project, plan=plan.id, objective=key, terminal=terminal, characters=len(text))
    desk.changed()
    return {"type": "handed", "plan_id": plan.id, "project": project, "key": key, "terminal": terminal, "sent": sent, "why": why}
