"""The desk over a connection of its own, beside the avatar's conversation.

The conversation's connection is not read while a question is answered or a card is open; a window
full of terminals cannot wait for that. So the avatar opens a second one for the desk, and one more
for each terminal it shows (terminal_stream.py). See docs/ipc-protocol.md, "The desk".
"""

from __future__ import annotations

import json
import threading
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from abel_core import attachments
from abel_core.desk import Desk
from abel_core.desk_store import DeskError
from abel_core.objectives import KINDS, STATUSES, Objective
from abel_core.terminal_stream import Line, size_of

if TYPE_CHECKING:
    from abel_core.run_pilot_view import View

WATCH_EVERY_S = 2.0
_TERMINAL = Field(pattern=r"^t[1-9][0-9]{0,8}\z", max_length=10)
_BESIDE = Field(default="", pattern=r"^(t[1-9][0-9]{0,8})?\z")  # a terminal whose folder is meant: no folder is ever named
_SEEN = Field(default="", pattern=r"^([0-9a-f]{16}\.[0-9a-f]{16})?\z")  # the card's mark of the folder it showed


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class RunObserve(_Strict):
    type: Literal["run_observe"]
    project: int = Field(gt=0, lt=2**53)
    run: str = Field(pattern=r"^[0-9a-f]{32}\z")
    request: int = Field(gt=0, lt=2**53)
    after: int = Field(ge=0, le=256)
    schema_version: int = Field(ge=1, le=1)


class RunError(_Strict):
    type: Literal["run_error"] = "run_error"
    request: int = Field(gt=0, lt=2**53)
    code: Literal["cursor", "unavailable"]


class Observer(Protocol):
    def __call__(self, project: int, run: str, after: int, /) -> View | None: ...


def observe(source: Observer | None, ask: RunObserve) -> dict[str, Any]:
    """Only public View v1, never a desk dump or the text of an exception."""
    code = "unavailable"
    if source is not None:
        from abel_core.run_pilot_view import RunPage, View
        try:
            page = source(ask.project, ask.run, ask.after)
            if (type(page) is View and (page.project, page.run) == (ask.project, ask.run)
                    and page.cursor == min(page.version, ask.after + 32)
                    and page.cursor == ask.after + len(page.events) and page.version <= 256):
                reply = RunPage(request=ask.request, view=page).model_dump(mode="json")
                if len(json.dumps(reply).encode()) <= 65536:
                    return reply
        except DeskError as exc:
            if exc.code == "cursor":
                code = "cursor"
        except Exception:
            pass  # fail closed even on damaged private evidence
    return RunError(request=ask.request, code=code).model_dump()


def watch_run(source: Observer | None, line: Line, first: RunObserve) -> None:
    """A dedicated desk side connection. No ordinary desk commands or watcher."""
    ask = first
    # At most eight 32-event pages, plus one complete recovery pass.
    for remaining in reversed(range(16)):
        line.send(observe(source, ask))
        if not remaining:
            return
        raw = line.read()
        if raw is None:
            return
        next_ask = parse(raw)
        if not isinstance(next_ask, RunObserve):
            line.send(error("bad_message", "Expected a Run observation."))
            return
        ask = next_ask


class DeskGet(_Strict):
    type: Literal["desk_get"]


class DeskWatch(_Strict):
    type: Literal["desk_watch"]
    on: bool


class ProjectNew(_Strict):
    type: Literal["project_new"]
    folder: str = Field(max_length=4096)
    name: str = Field(default="", max_length=200)


class ProjectForget(_Strict):
    type: Literal["project_forget"]
    project: int


class TerminalNew(_Strict):
    type: Literal["terminal_new"]
    project: int
    kind: Literal["shell"]
    title: str = Field(default="", max_length=200)
    command: str = Field(default="", max_length=4000)
    beside: str = _BESIDE


class AgentCard(_Strict):
    type: Literal["agent_card"]
    project: int
    beside: str = _BESIDE


class AgentWorktrees(_Strict):
    type: Literal["agent_worktrees"]
    project: int = Field(gt=0, lt=2**63)
    agent: str = Field(min_length=1, max_length=20)
    request: int = Field(gt=0, lt=2**53)


class AgentStart(_Strict):
    type: Literal["agent_start"]
    project: int
    agent: str = Field(max_length=20)
    place: Literal["worktree", "folder", "beside", "existing"]
    beside: str = _BESIDE
    prompt: str = Field(default="", max_length=20000)  # what is too long is said, not dropped
    title: str = Field(default="", max_length=200)  # what it is for: names its branch
    seen: str = _SEEN
    selection: str = Field(default="", pattern=r"^([0-9a-f]{32})?\z")
    adopt: bool = False

    @model_validator(mode="after")
    def destination(self):
        if self.place == "existing":
            if not self.selection or self.beside or self.title or self.seen:
                raise ValueError("Select exactly one worktree.")
        elif self.selection or self.adopt:
            raise ValueError("Only an existing worktree can be adopted.")
        return self


class PlanRequest(_Strict):
    project: int = Field(gt=0, lt=2**63)
    plan_id: int = Field(gt=0, lt=2**63)
    revision: int = Field(ge=0, lt=2**63)
    stamp: int = Field(ge=0, lt=2**63)


class PlanManage(PlanRequest):
    type: Literal["plan_manage"]
    action: Literal["create", "rename", "duplicate", "select", "pause", "resume", "archive", "restore", "complete", "delete"]
    name: str = Field(default="", max_length=60)
    target: int = Field(default=0, ge=0, lt=2**63)
    confirm: bool = False


class HandoffCard(PlanRequest):
    type: Literal["handoff_card"]
    key: str = Field(max_length=10)


class HandoffStart(PlanRequest):
    type: Literal["handoff_start"]
    key: str = Field(max_length=10)
    text: str = Field(max_length=20000)  # what is too long is said, not dropped
    agent: str = Field(default="", max_length=20)
    place: Literal["worktree", "folder"] = "worktree"
    start: str = Field(default="", max_length=200)
    terminal: str = Field(default="", pattern=r"^(t[1-9][0-9]{0,8})?\z")
    sure: bool = False
    seen: str = _SEEN


class TerminalAct(_Strict):
    type: Literal["terminal_again", "terminal_outside", "terminal_like", "terminal_folder", "desk_files"]
    terminal: str = _TERMINAL


class DeskDiff(_Strict):
    type: Literal["desk_diff"]
    terminal: str = _TERMINAL
    path: str = Field(min_length=1, max_length=4096)
    commit: str | None = Field(default=None, pattern=r"^([0-9a-f]{40,64})?\z")  # "": not committed yet


class TerminalImage(_Strict):
    """One part of a picture the owner pasted into an agent's terminal (see attachments.py)."""

    type: Literal["terminal_image"]
    terminal: str = _TERMINAL
    index: int = Field(ge=0, le=1000)
    last: bool
    data: str = Field(max_length=attachments.MAX_PART_CHARS)


class TerminalRename(_Strict):
    type: Literal["terminal_rename"]
    terminal: str = _TERMINAL
    title: str = Field(max_length=200)


class TerminalMove(_Strict):
    type: Literal["terminal_move"]
    terminal: str = _TERMINAL
    project: int


class TerminalClose(_Strict):
    type: Literal["terminal_close", "worktree_remove"]
    terminal: str = _TERMINAL
    sure: bool = False


class WorkspaceStream(_Strict):
    type: Literal["workspace_stream"]
    control: bool
    capture: str = Field(pattern=r"^[0-9a-f]{1,64}$")


class WorkspaceClose(_Strict):
    type: Literal["workspace_close", "workspace_focus"]
    capture: str = Field(pattern=r"^[0-9a-f]{1,64}$")
    window: int = Field(ge=1, le=2**31)


class WindowsGet(_Strict):
    type: Literal["windows_get"]


class WindowGo(_Strict):
    type: Literal["window_go", "window_here"]
    window: str = Field(max_length=20)


class ComposeSend(_Strict):
    type: Literal["compose_send"]
    terminal: str = _TERMINAL
    text: str = Field(max_length=20000)
    sure: bool = False
    helped: bool = False


class ComposeImprove(_Strict):
    type: Literal["compose_improve"]
    terminal: str = _TERMINAL
    n: int = Field(ge=0, le=2**31)
    text: str = Field(max_length=20000)


class ComposeStop(_Strict):
    type: Literal["compose_stop"]


class PlanGet(_Strict):
    type: Literal["plan_get"]
    project: int = Field(gt=0, lt=2**63)


class PlanGoal(PlanRequest):
    type: Literal["plan_goal"]
    goal: str = Field(max_length=4000)
    wants: str = Field(max_length=4000)


class PlanClear(PlanRequest):
    type: Literal["plan_clear"]
    confirm: bool


class ObjectiveIn(_Strict):
    key: str = Field(pattern=r"^(O[1-9][0-9]{0,5})?\z")
    title: str = Field(max_length=400)
    goal: str = Field(max_length=4000)
    done_when: list[str] = Field(max_length=6)
    needs: list[str] = Field(max_length=40)
    parent: str = Field(pattern=r"^(O[1-9][0-9]{0,5})?\z")
    kind: Literal[KINDS]  # type: ignore[valid-type]
    agent: str = Field(max_length=40)


class ObjectiveSave(PlanRequest):
    type: Literal["objective_save"]
    objective: ObjectiveIn


class ObjectiveDrop(PlanRequest):
    type: Literal["objective_drop"]
    confirm: bool
    key: str = Field(max_length=10)


class ObjectiveStatus(PlanRequest):
    type: Literal["objective_status"]
    key: str = Field(max_length=10)
    status: Literal[STATUSES]  # type: ignore[valid-type]
    note: str = Field(default="", max_length=1000)


class PlanDraft(PlanRequest):
    type: Literal["plan_draft"]
    goal: str = Field(max_length=4000)
    notes: str = Field(max_length=16000)


class PlanDraftStop(PlanRequest):
    type: Literal["plan_draft_stop"]


class PlanAccept(PlanRequest):
    type: Literal["plan_accept"]


class StreamOpen(_Strict):
    type: Literal["terminal_stream"]
    terminal: str = _TERMINAL
    columns: int
    rows: int


_KINDS: dict[str, type[_Strict]] = {
    "run_observe": RunObserve,
    "desk_get": DeskGet, "desk_watch": DeskWatch, "project_new": ProjectNew, "project_forget": ProjectForget, "terminal_new": TerminalNew,
    "terminal_again": TerminalAct, "terminal_outside": TerminalAct, "terminal_like": TerminalAct, "terminal_folder": TerminalAct, "worktree_remove": TerminalClose, "desk_files": TerminalAct, "desk_diff": DeskDiff, "terminal_image": TerminalImage, "terminal_move": TerminalMove,
    "agent_card": AgentCard, "agent_worktrees": AgentWorktrees, "agent_start": AgentStart, "terminal_rename": TerminalRename, "terminal_close": TerminalClose,
    "compose_send": ComposeSend, "compose_improve": ComposeImprove, "compose_stop": ComposeStop,
    "terminal_stream": StreamOpen, "windows_get": WindowsGet, "window_go": WindowGo, "window_here": WindowGo,
    "plan_manage": PlanManage, "plan_get": PlanGet, "plan_goal": PlanGoal, "plan_clear": PlanClear, "objective_save": ObjectiveSave, "objective_drop": ObjectiveDrop,
    "objective_status": ObjectiveStatus, "plan_draft": PlanDraft, "plan_draft_stop": PlanDraftStop, "plan_accept": PlanAccept,
    "handoff_card": HandoffCard, "handoff_start": HandoffStart, "workspace_focus": WorkspaceClose, "workspace_close": WorkspaceClose, "workspace_stream": WorkspaceStream,
}  # fmt: skip


def parse(line: bytes) -> _Strict | None:
    """The message for the desk in this line, or None when it is not one."""
    try:
        data = json.loads(line.decode("utf-8"))
        model = _KINDS[data["type"]]
        if model is RunObserve:
            # This request is flat. json.loads normally keeps only the last
            # value of a repeated key, including escaped spellings.
            if len(line) > 1024 or len(json.loads(line, object_pairs_hook=list)) != len(data):
                return None
        return model.model_validate(data)
    except (UnicodeDecodeError, ValueError, KeyError, TypeError, RecursionError, ValidationError):
        return None


def error(code: str, message: str, asked: _Strict | None = None) -> dict[str, Any]:
    about = {name: getattr(asked, name) for name in ("terminal", "project", "plan_id") if hasattr(asked, name)}
    return {"type": "error", "code": code, "message": message, **about}


def show(desk: Desk, line: Line, asked: StreamOpen) -> None:
    """One terminal over this connection, until either side ends."""
    size = size_of([asked.columns, asked.rows])
    try:
        if size is None:
            raise DeskError("bad_message", "That is not a size a terminal can have.")
        desk.stream(asked.terminal, line, size)
    except DeskError as exc:
        line.send(error(exc.code, str(exc), asked))


class DeskLine:
    """The desk's messages on one connection: each is answered with the whole desk, or an error."""

    def __init__(self, desk: Desk, line: Line) -> None:
        self.desk, self.line = desk, line
        self._told: dict[str, Any] | None = None  # the desk as it was last sent
        self._sending = threading.Lock()
        self._picture = attachments.Pending()
        self._watch: tuple[threading.Event, threading.Event] | None = None  # (stop, look now)

    def run(self, first: _Strict) -> None:
        asked: _Strict | None = first
        try:
            while True:
                if asked is None or isinstance(asked, StreamOpen | WorkspaceStream | RunObserve):
                    self._send(error("bad_message", "That message is not valid."))
                else:
                    self._answer(asked)
                raw = self.line.read()
                if raw is None:
                    return
                asked = parse(raw)
        except OSError:
            return  # the window has gone
        finally:
            self._watching(False)
            self.desk.improver.stop()  # nobody is there to read it

    def _send(self, message: dict[str, Any]) -> None:
        with self._sending:
            self.line.send(message)

    def _tell(self, always: bool = True, **more: Any) -> None:
        with self._sending:
            view = self.desk.view()
            if always or view != self._told:
                self._told = view
                self.line.send({**view, **more})

    def _answer(self, asked: _Strict) -> None:
        more = {}
        try:
            if isinstance(asked, WindowsGet | WindowGo) and asked.type != "window_here":
                if isinstance(asked, WindowGo):
                    self.desk.windows.go(asked.window)
                self._send({"type": "windows", "windows": [asdict(window) for window in self.desk.windows.look()]})
                return
            if isinstance(asked, AgentCard):
                self._send(self.desk.agent_card(asked.project, asked.beside))
                return
            if isinstance(asked, AgentWorktrees):
                self._send(self.desk.agent_worktrees(asked.project, asked.agent, asked.request))
                return
            if isinstance(asked, ComposeSend):
                self._send(self.desk.compose_send(asked.terminal, asked.text, asked.sure, asked.helped))
                return
            if isinstance(asked, ComposeImprove):
                self.desk.compose_improve(asked.terminal, asked.n, asked.text, self._send)  # answers when it is ready; the line goes on
                return
            if isinstance(asked, ComposeStop):
                self.desk.improver.stop()
                return
            if isinstance(asked, PlanGet | PlanRequest) and not isinstance(asked, HandoffStart):
                with self.desk._lock:
                    reply = self._plan(asked)
                self._send(reply)
                return
            if isinstance(asked, HandoffStart):
                handed = self.desk.handoff(asked.project, asked.key, asked.revision, asked.text, asked.agent, asked.place, asked.start, asked.terminal, asked.sure, asked.plan_id, asked.stamp, asked.seen)
                self._send(handed)
                more["new"] = handed["terminal"]  # shown once the desk has it
            elif isinstance(asked, DeskWatch):
                self._watching(asked.on)
            elif isinstance(asked, ProjectNew):
                self.desk.project_new(asked.folder, asked.name)
            elif isinstance(asked, ProjectForget):
                self.desk.project_forget(asked.project)
            elif isinstance(asked, TerminalNew):
                more["new"] = self.desk.terminal_new(asked.project, asked.title, asked.command, beside=asked.beside).name
            elif isinstance(asked, AgentStart):
                more["new"] = self.desk.agent_start(asked.project, asked.agent, asked.place, asked.prompt, title=asked.title,
                                                    beside=asked.beside, seen=asked.seen, selection=asked.selection, adopt=asked.adopt).name
            elif isinstance(asked, WindowGo):
                more["new"] = self.desk.terminal_in(self.desk.windows.folder(asked.window)).name
            elif isinstance(asked, TerminalImage):
                if asked.index == 0:
                    self._picture = attachments.Pending()  # one at a time: what never ended is dropped
                image = self._picture.part(asked.terminal, asked.index, asked.last, asked.data)
                if image is None:
                    return  # answered with its last part
                self.desk.terminal_image(asked.terminal, image)
            elif isinstance(asked, TerminalRename):
                self.desk.terminal_rename(asked.terminal, asked.title)
            elif isinstance(asked, TerminalMove):
                self.desk.terminal_move(asked.terminal, asked.project)
            elif isinstance(asked, TerminalClose):
                getattr(self.desk, asked.type)(asked.terminal, asked.sure)  # one of the two the message may have
            elif isinstance(asked, WorkspaceClose):
                if asked.type == "workspace_focus":
                    self.desk.workspace.focus(asked.window, asked.capture)
                else:
                    self.desk.workspace_close(asked.window, asked.capture)
            elif isinstance(asked, DeskDiff):
                self._send(self.desk.desk_diff(asked.terminal, asked.path, asked.commit))
                return
            elif isinstance(asked, TerminalAct):
                done = getattr(self.desk, asked.type)(asked.terminal)  # one of the few names the message may have
                if asked.type == "desk_files":
                    self._send(done)
                    return
                if asked.type == "terminal_like":
                    more["new"] = done.name
            self._tell(**more)
        except (DeskError, attachments.AttachError) as exc:
            self._send(error(exc.code, str(exc), asked))
        except OSError:
            raise
        except Exception:  # noqa: BLE001  (an unwritable log, say: told, and the line goes on)
            self._send(error("failed", "That did not work: see the core's log.", asked))

    def _plan(self, asked: _Strict) -> dict[str, Any]:
        desk = self.desk
        if isinstance(asked, PlanGet):
            return desk.plan_view(asked.project)
        plan = desk.plans.get(asked.project)
        if (asked.plan_id, asked.revision, asked.stamp) != (plan.id, plan.revision, plan.stamp + desk.drafts.moves(plan.id)):
            raise DeskError("old_plan", "The selected plan changed. Look at it again.")
        if isinstance(asked, PlanManage):
            return desk.manage_plan(plan, asked.action, asked.name, asked.target, asked.confirm)
        if isinstance(asked, PlanDraftStop):
            return desk.plan_draft_stop(asked.project, plan)
        if plan.state != "active" and not isinstance(asked, ObjectiveStatus):
            raise DeskError("not_ready", "Resume this plan first.")
        if isinstance(asked, HandoffCard):
            return desk.handoff_card(asked.project, asked.key)
        scope = desk.plans.at(plan.id, plan.stamp)
        if isinstance(asked, PlanClear | ObjectiveDrop) and not asked.confirm:
            raise DeskError("bad_plan", "Confirm this action first.")
        if isinstance(asked, PlanGoal):
            return desk.plan_goal(asked.project, asked.revision, asked.goal, asked.wants, scope=scope)
        if isinstance(asked, PlanClear):
            return desk.plan_clear(asked.project, asked.revision, scope=scope)
        if isinstance(asked, ObjectiveSave):
            o = asked.objective
            return desk.objective_save(asked.project, asked.revision, Objective(o.key, o.title, o.goal, tuple(o.done_when), tuple(o.needs), o.parent, o.kind, o.agent), scope=scope)
        if isinstance(asked, ObjectiveDrop):
            return desk.objective_drop(asked.project, asked.revision, asked.key, scope=scope)
        if isinstance(asked, ObjectiveStatus):
            return desk.objective_status(asked.project, asked.key, asked.status, asked.note, scope=scope)
        if isinstance(asked, PlanDraft):
            return desk.plan_draft(asked.project, asked.goal, asked.notes, plan)
        if isinstance(asked, PlanAccept):
            return desk.plan_accept(asked.project, asked.revision, scope=scope)
        return desk.plan_view(asked.project)

    def _watching(self, on: bool) -> None:
        """Look at the desk every two seconds, and at once when an agent reports, and send it when it changed. Nothing is looked at while nobody watches."""
        if self._watch is not None:
            stop, now = self._watch
            stop.set()
            now.set()
            self.desk.watchers.discard(now)
            self._watch = None
        if not on:
            return
        stop, now = self._watch = threading.Event(), threading.Event()
        self.desk.watchers.add(now)

        def look() -> None:
            while True:
                now.wait(WATCH_EVERY_S)
                now.clear()
                if stop.is_set():
                    return
                try:
                    self._tell(always=False)
                except DeskError:
                    continue
                except Exception:  # noqa: BLE001  (the window has gone, or the log cannot be written)
                    self.line.hang_up()  # seen at once, where an old desk that stays would not be
                    return

        threading.Thread(target=look, daemon=True).start()
