"""The desk: the owner's projects and their terminals, and the rules for them.

It puts together what there should be (desk_store.py) and what there is (tmux.py), and is all that
ipc.py talks to. Everything here is done because the owner clicked or typed it: no model has a tool,
a command or any other way to the desk, and nothing of a screen is kept, logged or given to one.
"""

from __future__ import annotations

import logging
import os
import pwd
import secrets
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from abel_core import agent_git, agents, agents_screen, fullmode, guest, gitbox, git_state, git_upgrade, worktree_picker
from abel_core.workspace import Workspace
from abel_core.agents import AgentKind, States
from abel_core.attachments import Attachment
from abel_core.audit import AuditError, AuditLog
from abel_core.compose import Improver, checked, is_typing
from abel_core.desk_store import MAX_AGENTS, DeskError, DeskStore, Project, Terminal
from abel_core import handoff
from abel_core.drafting import Drafts
from abel_core.objectives import Objective, Objectives, Plan, is_leaf, waits_for
from abel_core.permissions import SHELLS, shells
from abel_core.sessions import Sessions
from abel_core.terminal_stream import Line, TerminalStream
from abel_core.tmux import Late, Pane, Tmux, plain_env
from abel_core.pages import clean
from abel_core.windows import Windows
from abel_core.worktrees import Checkout, Place, Worktrees

MAX_STREAMS = 4
TYPED_EVERY_S = 60.0
# The owner's terminal program, when their settings name none: the first that is installed.
TERMINALS = (("ghostty", "-e"), ("kitty",), ("foot",), ("alacritty", "-e"))


def login_shell() -> str:
    """From the user's account: ``$SHELL`` can be anything in a service."""
    shell = pwd.getpwuid(os.getuid()).pw_shell
    return shell if os.path.isabs(shell) and os.access(shell, os.X_OK) else "/bin/sh"


def usable(folder: str) -> str:
    """The folder itself, links followed."""
    real = os.path.realpath(folder) if folder else ""
    if not os.path.isabs(folder) or not os.path.isdir(real) or not os.access(real, os.R_OK | os.X_OK):
        raise DeskError("bad_folder", "That folder is not there, or cannot be opened.")
    return real


def _run(argv: list[str]) -> None:
    subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=plain_env())


BEFORE_ENTER_S = 0.15  # a question that opens just then is seen
_NOT_READY = {
    "starting": "It is starting and may ask you something first. Give it its first prompt in its terminal.",
    "working": "It is working. Send it when it is done.",
    "waiting": "It asks you something. Answer it in its terminal.",
    "error": "It stopped with an error. Look at its terminal first.",
    "stopped": "Antigravity stopped without confirming completion. Check the terminal before continuing.",
    "conflict": "Antigravity reported a different conversation. Sending is blocked. Check the terminal, then exit the agent and use Open again for the saved conversation.",
    "unknown": "What it is doing is not known since ABEL restarted. It tells at its next step.",
    "running": "It does not report what it is doing, so a text could land in an open question. Type in its terminal.",
    "ended": "It has ended.",
}


class Desk:
    def __init__(self, store: DeskStore, tmux: Tmux, audit: AuditLog, shell: str | None = None, terminal: Sequence[str] | None = None,
                 run: Callable[[list[str]], None] = _run, kinds: Callable[[], dict[str, AgentKind]] | None = None,
                 screen: agents_screen.Screen | None = None) -> None:  # fmt: skip
        self.store, self.tmux, self.audit = store, tmux, audit
        try:
            git_upgrade.inventory(store)
        except (OSError, ValueError, DeskError) as exc:
            logging.getLogger(__name__).warning("Git inventory unavailable (%s). Check state storage before using Git.", type(exc).__name__)
            try:
                audit.log("git_inventory_failed", error=type(exc).__name__)
            except AuditError:
                pass  # Plans stay accessible even when state storage is unavailable.
        self._shell = shell
        self._terminal = tuple(terminal) if terminal else None
        self._run = run
        self.windows = Windows(self.shown_by)
        self.homes = store.path.parent / "agent-homes"  # what each kind of agent sees as its home
        self.trees = Worktrees(store.path.parent / "worktrees")
        self._selections: dict[str, worktree_picker.Selection] = {}
        self.plans = Objectives(store)
        self._removal_preview: dict[str, tuple] = {}
        self.dispatching: set[tuple[int, int]] = set()
        self._kinds = kinds or (lambda: agents.load(agents.default_path(Path.home())))
        self.host: Callable[[], Any] = lambda: None  # ABEL's agent as it is now, with the owner's rules for folders (set by the server)
        self.improver = Improver(lambda: self.host(), audit.log)
        self.drafts = Drafts(lambda: self.host(), audit.log, lambda: self.changed())
        self.states = States()
        self._notices = Sessions()  # only for what is worth a word, and in which words
        self.watchers: set[threading.Event] = set()  # set when an agent's state changes: the next look is now
        self._lock = threading.RLock()  # held by whatever changes rows or sessions
        self._streams: set[TerminalStream] = set()
        self._seen: dict[str, Pane] = {}  # as tmux last told it
        self.screen = screen
        self.report_lock = threading.RLock()
        self.workspace = Workspace(lambda: self.screen.socket() if self.screen is not None else None)
        if screen is not None:
            screen.tick = self._tidy

    @property
    def shell(self) -> str:
        """The one the owner chose, else the one of their account (also when the chosen one is gone)."""
        chosen = getattr(getattr(self.host(), "policy", None), "shell", None)
        return self._shell or shells().get(chosen or "") or login_shell()

    # --- what there is --------------------------------------------------------------------------

    def _look(self) -> dict[str, Pane] | None:
        """The panes by name, after telling the store of those that ended. None: tmux did not answer, and nothing is concluded."""
        panes = self.tmux.panes()
        if panes is None:
            return None
        found = {pane.name: pane for pane in panes}
        for row in self.store.terminals():
            pane = found.get(row.name)
            if row.ended is None and (pane is None or pane.dead):
                code = pane.code if pane else None
                with self.report_lock:
                    self.store.ended(row.name, code)
                    self.states.forget(row.name)
                    self._notices.forget_terminal(row.name)
                self.audit.log("terminal_end", terminal=row.name, code=code)
        self._seen = found
        if self.screen is not None:
            self.screen.settle(any(row.kind == "agent" and row.ended is None for row in self.store.terminals()))
        return found

    def _tidy(self) -> None:
        with self._lock:
            self._look()

    def _state(self, row: Terminal, pane: Pane | None) -> str:
        if row.ended is not None:
            return "ended"
        if row.kind == "agent":
            kind = self._kinds().get(row.agent)
            state = self.states.of(row.name)[0]
            if row.conflicted or state in ("conflict", "stopped"):
                return "unknown"
            return "running" if state == "unknown" and (kind is None or kind.source is None) else state  # it never reports
        at_prompt = pane is not None and pane.own and not row.command and pane.program in {os.path.basename(self.shell), os.path.basename(login_shell()), *SHELLS, "sh"}  # another may have been chosen since
        return "prompt" if at_prompt else "running"

    def _program(self, row: Terminal, pane: Pane | None) -> str:
        """What runs in it, in words. (tmux calls every agent ``bwrap``.)"""
        if row.kind == "agent":
            return self._kind_name(row.agent)
        return pane.program if pane else "Something"

    def _kind_name(self, key: str) -> str:
        try:
            kind = self._kinds().get(key)
        except DeskError:
            kind = None
        return kind.name if kind else (key or "An agent")

    def view(self) -> dict[str, Any]:
        with self._lock:
            panes = self._look()
            rows = self.store.terminals()
            projects = self.store.projects()
            seen = self._seen
        try:
            kinds = self._kinds()
        except DeskError:
            kinds = {}
        known = {row.name for row in rows}
        try:
            stamps, tasks = self.plans.stamps(), self.plans.tasks()
            bindings, plans = self.plans.bindings(), self.plans.lines()
        except DeskError:
            stamps, tasks, bindings, plans = {}, {}, {}, {}
        places = {folder: self.trees.place(folder) for folder in {one.folder for one in (*rows, *projects)}}

        def trees(project: Project) -> list[dict[str, Any]]:
            """The checkouts its terminals are in, its own first: no other folder of the repository is looked for."""
            own = places[project.folder]
            found = {one.id: one for one in (own, *(places[row.folder] for row in rows if row.project == project.id))}
            return [{**asdict(one), "main": one.id == own.id} for one in found.values()]

        def told(row: Terminal) -> dict[str, Any]:
            pane, task = seen.get(row.name), tasks.get(row.name)
            more = {}
            if row.kind == "agent":
                kind = kinds.get(row.agent)
                at = places[row.folder]
                on = at.branch if at.there and (row.branch or not row.ended) else row.branch
                more = {"agent": row.agent, "branch": row.branch, "on": on, "since": int(self.states.of(row.name)[1]), "reports": bool(kind and kind.source)}
            return {"id": row.name, "kind": row.kind, "title": row.title, "folder": row.folder, "command": row.command, "state": self._state(row, pane),
                    "program": self._program(row, pane) if pane and row.ended is None else "", "started": row.started, "ended": row.ended, "code": row.code, "objective": task["key"] if task and task["status"] == "in-progress" else "", "plan_id": bindings.get(row.name, 0), "task": task, "tree": places[row.folder].id, **more}  # fmt: skip

        more = {}
        if self.screen is not None:
            windows = self.workspace.look()
            more["workspace"] = {"windows": [asdict(one) for one in windows], "outside": self.workspace.outside(), "screen": "on" if self.screen.alive() else "off",
                                 "display": self.screen.display() or ""}  # fmt: skip
        return {
            "type": "desk", "away": panes is None, **more,
            "projects": [{"id": project.id, "name": project.name, "folder": project.folder, "there": os.path.isdir(project.folder),
                          "plan": self._plan_line(project.id, stamps), "plans": plans.get(project.id, []), "trees": trees(project),
                          "terminals": [told(row) for row in rows if row.project == project.id]} for project in projects],
            "found": [{"id": pane.name, "program": pane.program} for pane in seen.values() if pane.name not in known],
        }  # fmt: skip

    # --- projects -------------------------------------------------------------------------------

    def project_new(self, folder: str, name: str = "") -> Project:
        with self._lock:
            project = self.store.add_project(usable(folder), name)
            self.audit.log("project_new", project=project.id)
            return project

    def project_forget(self, project: int) -> None:
        """Off the list, with its ended terminals. No file is touched."""
        with self._lock:
            self._look()
            rows = self.store.terminals(project)
            if any(pid == project for pid, _ in self.dispatching) or any(self.drafts.of(p["id"]) for p in self.plans.summaries(project)):
                raise DeskError("not_ready", "Discard this project’s drafts first.")
            self.store.forget_project(project)
            for row in rows:
                self.tmux.kill(row.name)  # what is left of it: its last screen
            self.audit.log("project_forget", project=project)

    # --- the plan -------------------------------------------------------------------------------

    def plan_view(self, project: int, plan: Plan | None = None) -> dict[str, Any]:
        """The plan as the window shows it: with each objective, whether it is a leaf, what it waits for, whether it
        changed since it was handed over, and whether the terminal on it is still there."""
        self._project(project)
        plan = plan or self.plans.get(project)
        open_rows = {row.name for row in self.store.terminals(project) if row.ended is None}
        draft = self.drafts.of(plan.id)
        if draft is not None:
            shown = Plan(project, draft["goal"], 0, tuple(draft["objectives"]), 0)
            draft["objectives"] = [_told(shown, o, open_rows) for o in shown.objectives]
        try:
            kinds = self._kinds()
        except DeskError:
            kinds = {}
        return {"type": "oplan", "project": project, "plan_id": plan.id, "plans": self.plans.summaries(project), "goal": plan.goal, "wants": plan.wants, "revision": plan.revision, "stamp": plan.stamp + self.drafts.moves(plan.id),
                "agents": [{"key": kind.key, "name": kind.name, "prompt": kind.prompt is not None} for kind in kinds.values()],
                "objectives": [_told(plan, o, open_rows) for o in plan.objectives], "draft": draft}  # fmt: skip

    def _plan_line(self, project: int, stamps: dict[int, tuple[int, int, int, int]]) -> dict[str, int] | None:
        """What ``desk`` says of a plan: its stamp moves with a proposal being written, too."""
        if project not in stamps:
            return None
        plan_id, stamp, done, of = stamps[project]
        moves = self.drafts.moves(plan_id)
        return {"id": plan_id, "stamp": stamp + moves, "done": done, "of": of}

    def plan_draft(self, project: int, goal: str, notes: str, plan: Plan | None = None) -> dict[str, Any]:
        """The local brain proposes; nothing is kept until ``plan_accept``."""
        plan = plan or self.plans.get(project)
        if plan.state != "active":
            raise DeskError("not_ready", "Resume this plan first.")
        if plan.objectives:
            raise DeskError("exists", "This plan already has objectives. Create another plan or edit this one.")
        self.drafts.ask(self._project(project), plan.id, goal, notes)
        return self.plan_view(project)

    def plan_draft_stop(self, project: int, plan: Plan | None = None) -> dict[str, Any]:
        self.drafts.stop((plan or self.plans.get(project)).id)
        return self.plan_view(project)

    def plan_accept(self, project: int, revision: int, *, scope: Objectives | None = None) -> dict[str, Any]:
        goal, objectives, notes = self.drafts.take((scope or self.plans).get(project).id)
        plan = (scope or self.plans).accept(project, revision, goal, objectives, notes or None)
        self.drafts.stop(plan.id)
        return self._planned(project, "accept", plan)

    def _planned(self, project: int, what: str, plan: Plan) -> dict[str, Any]:
        """Logged without a word of it, and the watchers told."""
        self.audit.log("plan_change", project=project, plan=plan.id, what=what, revision=plan.revision)
        self.changed()
        return self.plan_view(project, plan)

    def manage_plan(self, plan: Plan, action: str, name: str, target: int, confirm: bool) -> dict[str, Any]:
        if action in ("delete", "archive", "complete") and ((plan.project, plan.id) in self.dispatching or self.drafts.of(plan.id)):
            raise DeskError("not_ready", "Wait for handoffs and discard any draft first.")
        result = self.plans.at(plan.id, plan.stamp).manage(plan.project, plan.revision, action, name, target, confirm)
        self.audit.log("plan_change", project=plan.project, plan=plan.id, selected=result.id, what=action, revision=result.revision)
        self.changed()
        return self.plan_view(plan.project, result)

    def plan_goal(self, project: int, revision: int, goal: str, wants: str = "", *, scope: Objectives | None = None) -> dict[str, Any]:
        return self._planned(project, "goal", (scope or self.plans).goal(project, revision, goal, wants))

    def plan_clear(self, project: int, revision: int, *, scope: Objectives | None = None) -> dict[str, Any]:
        return self._planned(project, "clear", (scope or self.plans).clear(project, revision))

    def objective_save(self, project: int, revision: int, objective: Objective, *, scope: Objectives | None = None) -> dict[str, Any]:
        return self._planned(project, "save", (scope or self.plans).save(project, revision, objective))

    def objective_drop(self, project: int, revision: int, key: str, *, scope: Objectives | None = None) -> dict[str, Any]:
        return self._planned(project, "drop", (scope or self.plans).drop(project, revision, key))

    def objective_status(self, project: int, key: str, status: str, note: str = "", *, scope: Objectives | None = None) -> dict[str, Any]:
        """The owner's: from the window "in progress" means "I do this myself", with no terminal on it; a hand-off is handoff.py's."""
        with self._lock:
            return self._planned(project, "status", (scope or self.plans).status(project, key, status, note))

    # --- terminals ------------------------------------------------------------------------------

    def _launch_agent(self, row, program):
        if self.screen is None or not program:
            raise DeskError("no_screen", "Protected agents require a private screen.")
        command = agents.protected(row.agent, row.repo, program)
        env = self.screen.need()
        return command, {"WAYLAND_DISPLAY": env["WAYLAND_DISPLAY"], "XDG_RUNTIME_DIR": str(self.screen.folder.parent),
                         "ABEL_GUEST_HOME": str(self.homes), "ABEL_GIT_BRANCH": row.branch}

    def accepts_report(self, name, token, source=None):
        try:
            row = self.store.terminal(name)
            if row.kind == "shell":
                return True
            if row.ended is not None or not token or not secrets.compare_digest(self.store.launch(name), token):
                return False
            return source is None or self._kind(row.agent).source == source
        except DeskError:
            return False

    def _start(self, row: Terminal, program: list[str] | None = None, path: str = "", still: Callable[[], None] | None = None,
               selection: worktree_picker.Selection | None = None) -> None:
        """``program``: an agent's, and then ``path`` is its PATH. ``still``: raises when its folder is not what the owner was
        shown any more; asked last of all, since getting a screen ready can take a while."""
        # With a command the shell is interactive, so that the owner's aliases work; its end is the terminal's end.
        self.audit.log("terminal_start", terminal=row.name, kind=row.kind)  # first: nothing runs that is not logged
        self.tmux.ensure()
        shell = [self.shell, "-i", "-c", row.command] if row.command else [self.shell, "-l"]
        env = None
        if row.kind == "agent":
            program, env = self._launch_agent(row, program)
            with self.report_lock:
                env.update(ABEL_LAUNCH=self.store.launch(row.name, secrets.token_hex(16)), ABEL_AGENT=row.name)
                self.states.started(row.name)  # before it can report
            kind = self._kinds().get(row.agent)
            if kind is None or kind.source is None:
                self.states.silent(row.name)
        elif self.trees.place(row.folder).made:
            # Even an interactive prompt can run Git. Keep shells here in a
            # private namespace, with no owner home, startup files or metadata writes.
            try:
                at = gitbox.layout(Path(row.folder))
                if not at or at.own == at.common:
                    raise gitbox.Unsafe("Cannot protect this worktree shell.")
                git_upgrade.check(at)
                shell = [sys.executable, "-I", "-m", "abel_core.gitbox", "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
                         "--setenv", "TERM", "tmux-256color", "--setenv", "HOME", "/tmp", "--setenv", "LANG", "C.UTF-8",
                         "--bind", str(at.top), str(at.top), "--ro-bind", str(at.top / ".git"), str(at.top / ".git"),
                         "--ro-bind", str(at.common), str(at.common), "--chdir", row.folder, "--", *shell]
            except (OSError, ValueError):
                raise DeskError("bad_folder", "Cannot protect a shell in this worktree.") from None
        if still is not None:
            still()
        if selection:
            self._check_existing(selection, row.name)
            env.update(ABEL_GIT_CHECKOUT=selection.identity, ABEL_GIT_COMMIT=selection.commit)
        self.tmux.start(row.name, row.folder, program or shell, path=path, env=env)

    def terminal_new(self, project: int, title: str = "", command: str = "", folder: str | None = None, beside: str = "") -> Terminal:
        """``folder``: the project's own when none is given. ``beside``: a terminal of this project, whose folder it gets."""
        with self._lock:
            self._look()  # those that ended make room
            if beside:
                folder = self._beside(project, beside).folder
            own = next((one.folder for one in self.store.projects() if one.id == project), None)
            if own is None:
                raise DeskError("not_found", "There is no such project.")
            row = self.store.add_terminal(project, title, usable(folder or own), command)
            try:
                self._start(row)
            except Late:
                raise  # it stays on the list: the next look says whether it runs
            except Exception:
                self.store.drop(row.name)
                raise
            return row

    def terminal_in(self, folder: str) -> Terminal:
        """A shell in this folder (``abel term``), whose project is made if there is none."""
        with self._lock:
            real = usable(folder)
            project = self.store.project_at(real) or self.project_new(real)
            return self.terminal_new(project.id)

    def terminal_again(self, name: str) -> None:
        """An ended one, started as it was."""
        with self._lock:
            panes = self._look()
            row = self.store.terminal(name)
            if row.ended is None:
                raise DeskError("still_running", "That terminal has not ended.")
            if panes is None:
                raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.")
            usable(row.folder)
            self.store.room(row.kind)
            program, path, still = None, "", None
            if row.kind == "agent":
                kind = self._kind(row.agent)
                self._may_use(self._project(row.project).folder, kind, destination=Path(row.folder) if row.branch else None)
                if row.branch:
                    self._free(row)
                    still = lambda: self._its_branch(row)  # noqa: E731
                    still()
                else:
                    self._alone_in(row.folder)
                path = agents.login_path(self.shell)
                program = agents.argv(kind, path, resume=row.session)
            self.tmux.kill(name)  # its last screen
            # A fast hook must see the new launch and the live row together.
            with self.report_lock:
                try:
                    self._start(row, program, path, still)
                except Late:
                    self.store.again(name)  # the next look says whether it runs
                    raise
                self.store.again(name)

    def terminal_close(self, name: str, sure: bool = False) -> None:
        with self._lock:
            panes = self._look()
            row = self.store.terminal(name)
            if panes is None:
                raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.")
            pane = panes.get(name)
            at, others = self.trees.place(row.folder), self._others_in(row)
            if not sure:
                runs = self._state(row, pane) not in ("prompt", "ended")
                # the last one in a worktree, an agent or a shell: what could be done with that worktree goes with it
                if at.made and os.path.isdir(at.id) and not others and not any(self.trees.place(one.folder).id == at.id for one in self.store.projects()):
                    what = f"Its folder and its branch {at.branch}" if at.branch else "Its folder, where no branch is checked out,"
                    raise DeskError("keeps_folder", (f"{self._program(row, pane)} still runs in it, and what it has not saved is lost. " if runs else "") +
                                    f"{what} {'stay' if at.branch else 'stays'}. Find it under Existing worktree in the original project. " +
                                    ("“Remove its folder” in its menu takes the folder away as well." if row.ended else "To take the folder away as well, end what runs here, then use “Remove its folder” in its menu."))  # fmt: skip
                if runs:
                    raise DeskError("still_running", f"{self._program(row, pane)} still runs in it.")
            heirs = self._heirs(row, at, others)
            self.tmux.kill(name)
            self.store.drop(name, heirs)
            if row.ended is None:
                self.audit.log("terminal_end", terminal=name, code=None)

    def terminal_rename(self, name: str, title: str) -> None:
        self.store.rename(name, title)

    def terminal_move(self, name: str, project: int) -> None:
        with self._lock:
            self.store.move(name, project)

    def terminal_like(self, name: str) -> Terminal:
        """Another one with the same folder and command."""
        with self._lock:
            row = self.store.terminal(name)
            if row.kind != "shell":
                raise DeskError("bad_message", "An agent is started from its project, not copied.")
            return self.terminal_new(row.project, "", row.command, row.folder)

    # --- agents ---------------------------------------------------------------------------------

    def _project(self, project: int) -> Project:
        found = next((one for one in self.store.projects() if one.id == project), None)
        if found is None:
            raise DeskError("not_found", "There is no such project.")
        return found

    def _kind(self, key: str) -> AgentKind:
        kind = self._kinds().get(key)
        if kind is None:
            raise DeskError("no_agent", "There is no such agent.")
        return kind

    def _may_use(self, folder: str, kind: AgentKind, *, destination: Path | None = None) -> None:
        """The owner's rules for folders hold for an agent too: it sends what it reads to its maker."""
        host = self.host()
        if host is None or host.policy is None:
            raise DeskError("denied", "The rules for folders are not known here, so no agent is started.")
        brain = host.session.brains.all.get(kind.brain) if kind.brain and host.session is not None else None
        try:
            local = brain is not None and brain.local_only
            policy = host.policy
            source = fullmode.check_workdir(Path(folder), policy, local_only=local)
            if destination is not None:
                # The desk mounts one managed checkout under state. Never authorize state
                # as a project. Apply additional exclusions to the guest's actual mount.
                state = self.store.path.parent.resolve()
                if (any(path != state and (destination.is_relative_to(path) or path.is_relative_to(destination))
                        for path in policy.deny_paths)
                        or any(policy.is_private(Path(part)) for part in destination.relative_to(state).parts)):
                    raise ValueError("The destination is closed by the privacy rules.")
                if not local and any(destination.is_relative_to(path) or path.is_relative_to(destination)
                                     or path.is_relative_to(source) for path in policy.local_only_paths):
                    raise ValueError("This agent cannot use local-only folders.")
        except ValueError as exc:
            raise DeskError("denied", str(exc)) from None

    def _alone_in(self, folder: str, *, except_name: str = "", rows: Sequence[Terminal] | None = None) -> None:
        """No two agents in one real folder, nor one in a folder inside the other's: they would undo each other's work."""
        mine = Path(folder)
        for row in self.store.terminals() if rows is None else rows:
            if row.name != except_name and row.kind == "agent" and row.ended is None and (mine.is_relative_to(row.folder) or Path(row.folder).is_relative_to(mine)):
                raise DeskError("busy_folder", f"{row.title} works in that folder already. Give this one a branch of its own.")

    def _beside(self, project: int, name: str) -> Terminal:
        row = self.store.terminal(name)
        if row.project != project:
            raise DeskError("bad_message", "That terminal is in another project.")
        return row

    def _others_in(self, row: Terminal) -> list[Terminal]:
        """The other terminals in the same checkout."""
        at = self.trees.place(row.folder).id
        return [one for one in self.store.terminals() if one.name != row.name and self.trees.place(one.folder).id == at]

    def _free(self, row: Terminal) -> None:
        """Two agents in one worktree would undo each other's work, as they would in the project's folder."""
        for one in (row, *self._others_in(row)):
            if one.kind == "agent" and one.ended is None:
                raise DeskError("busy_folder", f"{one.title} works in that folder already.")

    def _worktree(self, row: Terminal) -> tuple[Checkout, str]:
        """The worktree this terminal is in, as git has it now, and the checkout of the owner's it belongs to. What was written
        down when it was made says only which repository that has to be; with no such row left, it is the project's."""
        at = self.trees.place(row.folder)
        if not at.made:
            raise DeskError("bad_message", "That is not a folder made for an agent.")
        known = [one for one in (*self._others_in(row), row) if one.repo and one.project == row.project]
        newest = [max(known, key=lambda one: one.id).repo] if known else []
        return self.trees.made(at.id, [*newest, self._project(row.project).folder])

    def _branch_in(self, row: Terminal) -> tuple[Checkout, str]:
        """The same, for an agent to work in."""
        at, repo = self._worktree(row)
        if not at.branch:
            raise DeskError("no_branch", f"No branch is checked out in that folder (it is at {at.commit[:8] or 'no commit'}), so an agent's commits would be on none. "
                            "Switch to a branch there, or finish the rebase or merge that is open.")  # fmt: skip
        return at, repo

    def _its_branch(self, row: Terminal) -> None:
        """For an agent that is opened again: it goes on with the work on its own branch, not with whatever is there now."""
        at, _ = self._branch_in(row)
        if at.branch != row.branch:
            raise DeskError("other_branch", f"Its folder is on {clean(at.branch)} now, and it worked on {clean(row.branch)}. Switch that folder back to open it again, or start a new agent there.")

    @staticmethod
    def _as_shown(at: Checkout | None, seen: str) -> None:
        """``seen``: what the card had of this checkout. The owner said yes to that one, on that branch."""
        if at is not None and at.seen == seen:
            return
        if at is None or not seen:
            raise DeskError("old_card", "Nothing was started: that folder is not what a card showed. Look at it again.")
        now = f"on {clean(at.branch)}" if at.branch else f"on no branch (at {at.commit[:8]})"
        if at.seen.partition(".")[0] != seen.partition(".")[0]:
            raise DeskError("old_card", f"Nothing was started. Another worktree or repository is in that folder now, {now}. Look at it again.")
        raise DeskError("old_card", f"Nothing was started. That folder is {now} now, which is not what the card showed. Look at it again.")

    def _heirs(self, row: Terminal, at: Place, others: list[Terminal]) -> list[str]:
        """Who keeps what this one, about to be closed, knows of its worktree: the commit it began at, and whose it is. The oldest
        agent there, if this one is older still; else the terminals that know nothing of it."""
        if not row.repo or not others or not os.path.isdir(at.id):
            return []
        knowing = [one for one in others if one.repo]
        if any(one.id < row.id for one in knowing):
            return []
        try:
            self.trees.made(at.id, [row.repo])
        except DeskError as exc:
            if exc.code == "git":
                raise  # it was too slow to tell: nothing is closed yet, and it can be tried again
            return []  # another worktree took its place, of which this one knows nothing
        return [one.name for one in knowing[:1] or others] if self.trees.holds(at.id, row.since) else []

    def agent_worktrees(self, project: int, agent: str, request: int) -> dict[str, Any]:
        """One snapshot for the picker. Never run this from the desk watcher."""
        reply = dict(type="agent_worktrees", project=project, agent=agent, request=request, items=[], problem="", more=0)
        try:
            with self._lock:
                self._selections.clear()
                available = self._look() is not None
                project_folder = Path(usable(self._project(project).folder))
                rows = self.store.terminals()
                full = sum(row.kind == "agent" and row.ended is None for row in rows) >= MAX_AGENTS
                kind = self._kind(agent)
                self._may_use(str(project_folder), kind)
                if not agents.found_at(kind, agents.login_path(self.shell)):
                    raise DeskError("no_agent", "This agent is not installed.")
            source = gitbox.layout(project_folder)
            if not source:
                raise DeskError("bad_folder", "This project is not in a Git repository.")
            if source.own != source.common:
                self._may_use(str(source.common.parent), kind)
            base = self.store.path.parent.resolve() / "worktrees"
            listed = worktree_picker.linked(source)
            reply["more"] = max(0, len(listed) - worktree_picker.LIMIT)
            choices = {}
            for name, branch, detached in listed[:worktree_picker.LIMIT]:
                item = dict(folder=name, branch=branch, detached=detached, modified=None, origin="unknown",
                            terminals=[], why="", selection="")
                reply["items"].append(item)
                if not name.isprintable() or not branch.isprintable():
                    item.update(folder=ascii(name), branch=ascii(branch), why="Unsupported characters in the path or branch.")
                    continue
                associated = [row for row in rows if row.project == project and Path(row.folder).is_relative_to(name)]
                item["terminals"] = [f"{row.title} ({row.name}, {'ended' if row.ended else 'open'})" for row in associated[:4]]
                try:
                    at, folder = worktree_picker.destination(source, project_folder, base, name)
                    item["folder"] = str(folder)
                    self._may_use(str(project_folder), kind, destination=folder)
                    identity = git_state.checkout_id(at)
                    item["origin"] = agent_git.origin(at)
                    if not available:
                        raise DeskError("no_tmux", "Cannot check open agents. Refresh when tmux is available.")
                    self._alone_in(name, rows=rows)
                    if full:
                        raise DeskError("full", f"{MAX_AGENTS} agents run already. End one to start another.")
                    with git_state.exclusive(at):
                        tip, item["modified"] = worktree_picker.inspect(at, folder, branch, status=True)
                    token = secrets.token_hex(16)
                    choices[token] = worktree_picker.Selection(project, agent, source, at, identity, folder, branch, tip, item["origin"])
                    item["selection"] = token
                except worktree_picker.ERRORS as exc:
                    item["why"] = str(worktree_picker.problem(exc))
            with self._lock:
                self._selections = choices
        except worktree_picker.ERRORS as exc:
            reply.update(problem=str(worktree_picker.problem(exc)), items=[])
        return reply

    def _check_existing(self, choice: worktree_picker.Selection, launching: str = "") -> None:
        """Under the desk lock, first before reserving a row and again after screen setup."""
        try:
            folder = usable(self._project(choice.project).folder)
            kind = self._kind(choice.agent)
            self._may_use(folder, kind, destination=choice.folder)
            if gitbox.layout(Path(folder)) != choice.source:
                raise DeskError("old_card", worktree_picker.CHANGED)
            if choice.source.own != choice.source.common:
                self._may_use(str(choice.source.common.parent), kind)
            base = self.store.path.parent.resolve() / "worktrees"
            at, target = worktree_picker.destination(choice.source, Path(folder), base, str(choice.checkout.top))
            if (at != choice.checkout or target != choice.folder or git_state.checkout_id(at) != choice.identity
                    or agent_git.origin(at) != choice.origin):
                raise DeskError("old_card", worktree_picker.CHANGED)
            self._alone_in(str(at.top), except_name=launching)
            with git_state.exclusive(at):
                tip, _ = worktree_picker.inspect(at, target, choice.branch, expected_commit=choice.commit)
                if tip != choice.commit or gitbox.layout(target) != at or git_state.checkout_id(at) != choice.identity:
                    raise DeskError("old_card", worktree_picker.CHANGED)
                if launching and choice.origin == "unknown":
                    self.audit.log("worktree_adopt", project=choice.project, terminal=launching)
                    agent_git.origin(at, record="adopted", expected=choice.identity)
        except worktree_picker.ERRORS as exc:
            raise worktree_picker.problem(exc) from None

    def agent_card(self, project: int, beside: str = "") -> dict[str, Any]:
        """What the card for a new agent shows: which there are, and what a branch of its own would and would not have.
        ``beside``: a terminal in an agent's worktree, for another agent there; then that folder is the only place."""
        with self._lock:
            self._look()  # those that ended make room
        row = self._beside(project, beside) if beside else None
        if row is not None and not self.trees.place(row.folder).made:
            raise DeskError("bad_message", "That is not a folder made for an agent.")
        folder = usable(self._project(project).folder)
        path = agents.login_path(self.shell)
        offered = []
        for kind in self._kinds().values():
            why = "" if agents.found_at(kind, path) else "not installed"
            try:
                if not why:
                    self._may_use(folder, kind)
            except DeskError as exc:
                why = str(exc)
            offered.append({"key": kind.key, "name": kind.name, "prompt": kind.prompt is not None, "why": why})
        at, repo = self.trees.checkout(folder), ""  # before the rest: what is said of it is never newer than its mark
        ground = self.trees.ground(folder)
        begins = (at.branch or at.commit[:8]) if at and ground.repo else ""
        seen = at.seen if at and ground.repo else ""
        try:
            if row:
                at, seen = None, ""
                at, repo = self._worktree(row)
                seen = at.seen
                self._branch_in(row)
                usable(row.folder)
                self._free(row)
            else:
                self._alone_in(folder)
            taken = ""
        except DeskError as exc:
            taken = str(exc)
        running = sum(row.kind == "agent" and row.ended is None for row in self.store.terminals())
        return {"type": "agent_card", "project": project, "folder": row.folder if row else folder, "agents": offered, "own_branch": bool(ground.commit), "repository": ground.repo is not None,
                "from": begins, "missing": list(ground.missing), "unsaved": ground.unsaved, "submodules": ground.submodules, "taken": taken,
                "room": max(0, MAX_AGENTS - running), "under": ground.under, "seen": seen, **({"beside": beside, "branch": clean(at.branch) if at else ""} if row else {})}  # fmt: skip

    def agent_start(self, project: int, agent: str, place: str, prompt: str = "", *, title: str = "", start: str = "",
                    tie: Callable[[Terminal], None] | None = None, beside: str = "", seen: str = "",
                    selection: str = "", adopt: bool = False) -> Terminal:
        """The owner's button on that card. ``place``: "worktree" (a branch and folder of its own), "folder" (the project's) or
        "beside" (the worktree of a terminal) or "existing" (a protected worktree selected from the project).
        ``seen``: the card's mark of the folder it showed. When another branch or another checkout is there by now, nothing starts.
        ``title``: what it is for, which names the branch only. A hand-off also gives ``start`` (the branch it begins from) and ``tie``, called
        once the row exists and before the program starts."""
        kind = self._kind(agent)
        prompt = checked(prompt) if prompt.strip() else ""
        path = agents.login_path(self.shell)
        program = agents.argv(kind, path, prompt)
        with self._lock:
            panes = self._look()
            owner = self._project(project)
            folder = usable(owner.folder)
            self.store.room("agent")
            self._may_use(folder, kind)
            named = self.store.free_title(project, kind.name)
            if place == "existing":
                if panes is None:
                    raise DeskError("no_tmux", "Cannot check open agents. Refresh the worktrees.")
                choice = self._selections.get(selection)
                if not choice or (choice.project, choice.agent) != (project, agent) or beside or start or tie or seen or title:
                    raise DeskError("old_card", worktree_picker.CHANGED)
                if (choice.origin == "unknown") != adopt:
                    raise DeskError("denied", "Confirm adoption of this worktree before starting.")
                self._check_existing(choice)
                self._selections.pop(selection)
                return self._begin(project, kind, named, str(choice.folder), program, path, choice.branch, choice.commit,
                                   str(choice.checkout.common.parent), selection=choice)
            if selection or adopt or place not in ("beside", "folder", "worktree"):
                raise DeskError("bad_message", "Choose one agent destination.")
            if place == "beside":
                row = self._beside(project, beside)
                self._free(row)
                at, repo = self._branch_in(row)
                self._as_shown(at, seen)
                self._may_use(folder, kind, destination=Path(row.folder))
                if not Path(folder).is_relative_to(repo):
                    self._may_use(repo, kind)  # the terminal came from another project
                return self._begin(project, kind, named, usable(row.folder), program, path, at.branch, at.commit, repo, tie=tie,
                                   still=lambda: self._as_shown(self._branch_in(row)[0], seen))  # fmt: skip
            at = self.trees.checkout(folder) if seen and not start else None  # with ``start`` it begins from the branch that names
            if seen and not start:
                self._as_shown(at, seen)
            if place == "folder":
                self._alone_in(folder)
                return self._begin(project, kind, named, folder, program, path, since=self.trees.commit(folder), tie=tie,
                                   still=(lambda: self._as_shown(self.trees.checkout(folder), seen)) if at else None)  # fmt: skip
        repo = self.trees.ground(folder).repo or ""  # not under the lock: a large repository takes a while to write
        tree, branch, since = self.trees.make(folder, owner.name, title.strip() or kind.name, start, at.commit if at else "")  # its own count: a closed one's branch stays
        try:
            with self._lock:
                return self._begin(project, kind, named, tree, program, path, branch, since, repo, tie=tie)
        except Late:
            raise
        except Exception:
            try:
                self.trees.undo(tree, repo, branch, since)
            except DeskError:
                pass  # what went wrong first is what the owner reads
            raise

    def _begin(self, project: int, kind: AgentKind, title: str, folder: str, program: list[str], path: str, branch: str = "", since: str = "", repo: str = "",
               tie: Callable[[Terminal], None] | None = None, still: Callable[[], None] | None = None,
               selection: worktree_picker.Selection | None = None) -> Terminal:
        row = self.store.add_agent(project, kind.key, title, folder, branch, since, repo)
        try:
            if tie is not None:
                tie(row)
            self._start(row, program, path, still, selection)
        except Late:
            raise  # it stays on the list: the next look says whether it runs
        except Exception:
            self.store.drop(row.name)
            raise
        return row

    def _block_conflict(self, row: Terminal, session: str) -> bool:
        """Under report_lock, including when a valid report exceeded the rate limit."""
        if not row.session or row.session == session or row.conflicted:
            return False
        self.states.conflict(row.name)
        self._notices.forget_terminal(row.name)
        self.changed()
        self.store.mark_conflict(row.name)
        return True

    def dropped_report(self, name: str, source: str, session: str) -> None:
        if source == "antigravity":
            row = self.store.terminal(name)
            if row.kind == "agent" and self._block_conflict(row, session):
                return
        self.states.lost(name)
        self.changed()

    def report(self, name: str, source: str, session: str, event: str) -> tuple[str, str | None] | None:
        """A hook of the agent in this terminal says what it is doing: (its title, what to tell the owner). None: it is no
        agent of the desk's, so the report is about a session the owner started by hand."""
        with self.report_lock:
            return self._report(name, source, session, event)

    def _report(self, name: str, source: str, session: str, event: str) -> tuple[str, str | None] | None:
        try:
            row = self.store.terminal(name)
            kind = self._kinds().get(row.agent) if row.kind == "agent" and row.ended is None else None
        except DeskError:
            return None
        if row.kind != "agent":
            return None
        if kind is None or kind.source != source or row.conflicted:
            return row.title, None
        before = self.states.of(name)[0]
        if before == "conflict":
            return row.title, None
        if source == "antigravity":
            # This provider has no SessionEnd. Never let a later root (including
            # after a core restart or reopen) take over this terminal's ID.
            if not agents.resumable(session):
                return row.title, None
            if self._block_conflict(row, session):
                return row.title, _NOT_READY["conflict"]
            if not row.session:
                self.store.in_session(name, session)
            if event == "started" or (before in ("error", "stopped") and event == "done"):
                # Identity alone never establishes readiness. A late successful
                # Stop cannot clear an interruption until work has resumed.
                return row.title, None
        state = self.states.report(name, session, event)
        if state is None:
            return row.title, None
        if source != "antigravity" and session != row.session and event != "gone" and agents.resumable(session):
            self.store.in_session(name, session)
        say = self._notices.update(source, name, event, self._project(row.project).name, time.monotonic())
        if state != before:
            self.changed()
        return row.title, say

    def delivery_block(self, row: Terminal) -> str:
        if row.conflicted or self.states.of(row.name)[0] == "conflict":
            return _NOT_READY["conflict"]
        return ""

    def compose_send(self, name: str, text: str, sure: bool = False, helped: bool = False) -> dict[str, Any]:
        """The owner's button: their text into an agent that waits for its next prompt, and Enter after it. ``sure``: they were
        told that something may stand in its line. ``helped``: a brain wrote it with them (for the log)."""
        text = checked(text)
        with self._lock:
            self._look()
            row = self.store.terminal(name)
            if row.kind != "agent":
                raise DeskError("bad_message", "A text is sent only to an agent.")
            if why := self.delivery_block(row):
                raise DeskError("not_ready", why)
            before = self.states.of(name)
            if row.ended is not None or before[0] != "done":
                raise DeskError("not_ready", _NOT_READY["ended" if row.ended is not None else before[0]])
            if not self.tmux.takes_a_block(name):
                raise DeskError("not_ready", "It does not take a text just now. If you scrolled in it in a terminal of your own, go back to its end; else type in it yourself.")
            typed = self.states.half_typed(name, self.tmux.typed_outside(name))
            if typed and not sure:
                raise DeskError("half_typed", "Something may have been typed in it since its last turn, so its line may not be empty. Your text would come after it.")
            self.audit.log("compose_intent", terminal=name, chars=len(text), helped=helped)
            with self.report_lock:
                if self.states.of(name) != before:
                    raise DeskError("not_ready", self.delivery_block(row) or "The terminal changed. Check it before sending.")
                try:
                    self.tmux.paste(name, text)
                except DeskError:
                    self.states.typed(name)  # an answer that came too late: the text may stand there all the same
                    raise
            time.sleep(BEFORE_ENTER_S)
            same = self.tmux.takes_a_block(name) and (typed or not self.states.half_typed(name, self.tmux.typed_outside(name)))
            with self.report_lock:
                self.states.typed(name)  # until its next turn begins, the text may still stand there (before Enter: its hook is quick)
                sent = same and self.states.of(name) == before and self.tmux.enter(name)
            try:
                self.audit.log("compose_send", terminal=name, chars=len(text), helped=helped, sent=sent)
            except AuditError:
                raise Late("io_error", "The prompt may already be sent. Check the terminal before retrying. The result could not be logged.") from None
        return {"type": "compose_sent", "terminal": name, "sent": sent, "why": "" if sent else "The text stands in its line, not sent: something changed there meanwhile. Look at it first."}

    def terminal_image(self, name: str, image: Attachment) -> None:
        """The owner's paste: the picture becomes a file the agent can see, and its path stands in the agent's line, without Enter."""
        with self._lock:
            row = self.store.terminal(name)
            if row.kind != "agent":
                raise DeskError("bad_message", "A picture can be pasted only into an agent.")
            if not self.tmux.takes_a_block(name):
                raise DeskError("not_ready", "It does not take a picture just now. If you scrolled in it in a terminal of your own, go back to its end.")
            with self.report_lock:
                if why := self.delivery_block(row):
                    raise DeskError("not_ready", why)
                try:
                    path = guest.keep_image(self.homes / row.agent, image.data, image.mime.partition("/")[2])
                except OSError:
                    raise DeskError("failed", "The picture could not be saved where the agent can see it.") from None
                self.audit.log("terminal_typed", terminal=name, bytes=len(path))
                self.states.typed(name)
                self.tmux.paste(name, path)

    def handoff_card(self, project: int, key: str) -> dict[str, Any]:
        return handoff.card(self, project, key)

    def handoff(self, project: int, key: str, revision: int, text: str, agent: str = "", place: str = "worktree", start: str = "", terminal: str = "",
                sure: bool = False, plan_id: int | None = None, stamp: int | None = None, seen: str = "") -> dict[str, Any]:  # fmt: skip
        with self._lock:
            scope = (project, plan_id or self.plans.get(project).id)
            if scope in self.dispatching:
                raise DeskError("not_ready", "Another handoff is in progress.")
            self.dispatching.add(scope)
        try:
            return handoff.hand(self, project, key, revision, text, agent, place, start, terminal, sure, scope[1], stamp, seen)
        finally:
            with self._lock:
                self.dispatching.discard(scope)

    def compose_improve(self, name: str, number: int, text: str, tell: Callable[[dict[str, Any]], None]) -> None:
        self.improver.ask(number, text, self._project(self.store.terminal(name).project).name, tell)

    def desk_files(self, name: str) -> dict[str, Any]:
        """What an agent changed since it was started, as git tells it; for a shell (an agent may have been typed into it), what is
        not committed in its folder, or what changed in a worktree whose agent was closed, since that was made. In the project's own
        folder the owner's changes are among them."""
        row = self.store.terminal(name)
        since = self._since(row)
        at = self.trees.place(row.folder)
        files, count = self.trees.changed(row.folder, *since)
        commits = [asdict(one) for one in self.trees.commits(row.folder, *since)]
        return {"type": "desk_files", "terminal": name, "branch": at.branch or at.commit or row.branch if row.repo else "", "files": [asdict(one) for one in files], "count": count, "commits": commits}

    def desk_diff(self, name: str, path: str, commit: str | None = None) -> dict[str, Any]:
        """One file of desk_files' list, its lines as they changed: in all, or in one of its commits ("": not committed yet)."""
        row = self.store.terminal(name)
        lines, more = self.trees.diff(row.folder, *self._since(row), path, commit)
        return {"type": "desk_diff", "terminal": name, "path": path, "commit": commit, "lines": lines, "more": more}

    def _since(self, row: Any) -> tuple[str]:
        since = row.since if row.kind == "agent" or row.since else self.trees.ground(row.folder).commit
        if not since:
            raise DeskError("git", "This folder was not in a git repository with a commit when the agent began, so what it changed is not known."
                            if row.kind == "agent" else "This folder is not in a git repository with a commit.")  # fmt: skip
        return (since,)

    def workspace_close(self, window: int, capture: str) -> None:
        """A window on the agents' screen, at the owner's click. The log keeps its program, never its title."""
        if self.screen is None:
            raise DeskError("not_found", "That window is gone.")
        self.audit.log("workspace_close", program=self.workspace.close(window, capture), outcome="requested")

    def changed(self) -> None:
        for watcher in list(self.watchers):
            watcher.set()

    def worktree_remove(self, name: str, sure: bool = False) -> None:
        """The worktree that this ended terminal is in, and with it its row: there is nothing left to open again. The branch stays.
        ``sure``: the owner was told what goes."""
        with self._lock:
            self._look()
            row = self.store.terminal(name)
            at = self.trees.place(row.folder)
            if not at.made:
                raise DeskError("bad_message", "That terminal is not in a folder made for an agent.")
            running = next((one for one in (row, *self._others_in(row)) if one.ended is None), None)
            if running is not None:
                raise DeskError("still_running", f"{running.title} still runs in it.")
            now, repo = self._worktree(row)
            self.trees.check(at.id)
            gone = self.trees.ignored(at.id)
            selection = (now.seen, now.commit, tuple(gone))
            if not sure or self._removal_preview.pop(name, None) != selection:
                self._removal_preview[name] = selection
                more = f" and {len(gone) - 8} more" if len(gone) > 8 else ""
                also = f" What git ignores there is deleted too: {', '.join(gone[:8])}{more}." if gone else ""
                stays = f"Its branch {clean(now.branch)} stays, with all that was committed." if now.branch else "All that was committed stays."
                raise DeskError("not_sure", stays + also)
            self.trees.remove(at.id, repo)
            self.tmux.kill(name)
            self.store.drop(name)
            self.audit.log("worktree_remove", terminal=name)

    def terminal_folder(self, name: str) -> None:
        """Open its folder in the owner's file manager."""
        folder = usable(self.store.terminal(name).folder)
        opener = shutil.which("xdg-open")
        if opener is None:
            raise DeskError("failed", "xdg-open is not installed.")
        self._run_apart([opener, folder])

    def _run_apart(self, argv: list[str]) -> None:
        apart = shutil.which("uwsm")  # a unit of its own: else it would end with the core
        self._run([*([apart, "app", "--"] if apart else []), *argv])

    def attach_argv(self, name: str) -> list[str]:
        return self.tmux.argv("attach-session", "-t", f"=abel-{name}")

    def terminal_outside(self, name: str) -> None:
        """Show it in the owner's own terminal program too."""
        if self._there(name).dead:
            raise DeskError("not_found", "That terminal has ended. You can open it again.")  # no key would leave it
        for program, *more in (self._terminal,) if self._terminal else TERMINALS:
            if path := shutil.which(program):
                break
        else:
            raise DeskError("no_terminal", "Your terminal program was not found. Name it in policy.toml: [assistant] terminal = [\"ghostty\", \"-e\"].")
        self._run_apart([path, *more, *self.attach_argv(name)])

    def shown_by(self) -> list[int]:
        """The processes that show one of these terminals in a window of the owner's own."""
        return self.tmux.clients()

    def _there(self, name: str) -> Pane:
        """It is one of ours, and tmux still has it (an ended one too: its last screen)."""
        self.store.terminal(name)
        panes = self.tmux.panes()
        if panes is None:
            raise DeskError("no_tmux", "The terminals' server (tmux) did not answer.")
        pane = next((pane for pane in panes if pane.name == name), None)
        if pane is None:
            raise DeskError("not_found", "That terminal is gone. You can open it again.")
        return pane

    # --- streams --------------------------------------------------------------------------------

    def stream(self, name: str, line: Line, size: tuple[int, int]) -> None:
        """Show it over this connection until one side ends. Raises ``DeskError`` before anything is sent."""
        self._there(name)
        waiting, last = 0, 0.0

        def typed(keys: bytes) -> None:
            nonlocal waiting, last
            if keys and is_typing(keys):
                self.states.typed(name)
            waiting += len(keys)
            if waiting and (not keys or not last or time.monotonic() - last >= TYPED_EVERY_S):
                self.audit.log("terminal_typed", terminal=name, bytes=waiting)
                waiting, last = 0, time.monotonic()

        with self._lock:
            if len(self._streams) >= MAX_STREAMS:
                raise DeskError("full", f"{MAX_STREAMS} terminals are shown already.")
            stream = TerminalStream(self.tmux, name, line, size, typed)
            self._streams.add(stream)
        try:
            stream.run()
        finally:
            with self._lock:
                self._streams.discard(stream)
            typed(b"")  # what was not told yet

    def close(self) -> None:
        """End the streams and the agents' screen. The terminals go on."""
        self.improver.stop()
        if self.screen is not None:
            self.screen.stop()
        with self._lock:
            streams = list(self._streams)
        for stream in streams:
            stream.close()


def _told(plan: Plan, o: Objective, open_rows: set[str]) -> dict[str, Any]:
    """One objective as the window shows it."""
    return {"key": o.key, "title": o.title, "goal": o.goal, "done_when": list(o.done_when), "needs": list(o.needs), "parent": o.parent,
            "kind": o.kind, "agent": o.agent, "status": o.status, "note": o.note, "terminal": o.terminal, "branch": o.branch,
            "leaf": is_leaf(plan, o.key), "waits": [w.key for w in waits_for(plan, o.key)], "changed": o.handed > 0 and o.changed > o.handed,
            "there": bool(o.terminal) and o.terminal in open_rows}  # fmt: skip
