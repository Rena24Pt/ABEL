"""The two ways to reach the cloud brain, as tools.

- ``EscalateToCloud`` is offered to the local model. It can only say *what* to ask and
  which folders are needed; mode, model and budget stay with the user and the config.
- ``CloudCommand`` is the user's own ``/cloud``. It lives in a separate registry that is
  never shown to the model, and takes the per-request choices (model, budget, new session).

Both are ``cloud``-level tools: the registry asks the user before running them, and both
do their checks in ``describe`` (through ``CloudService.prepare``), so a request that
must not be sent is refused before anyone is asked.
"""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from abel_core.cloud import CloudRequest, CloudResult, CloudService
from abel_core.outgoing import MAX_FOLDERS, MAX_TASK_CHARS
from abel_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult


class EscalateParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task: str = Field(
        min_length=1,
        max_length=MAX_TASK_CHARS,
        description="The complete task for the cloud model, in plain words. It sees only this text and "
        "the folders you list, not this conversation. Never include passwords, keys or tokens.",
    )
    reason: str = Field(default="", max_length=300, description="One short sentence: why this needs the cloud model.")
    folders: list[str] = Field(
        default_factory=list,
        max_length=MAX_FOLDERS,
        description="Folders the cloud model needs to read, e.g. ['~/project']. As few and as specific as possible.",
    )


class EscalateToCloud(Tool):
    """Hand a hard task to a stronger cloud model. The user is asked to confirm first.

    Use it when a task needs deep reasoning: analysing several files together, explaining a
    complicated problem, writing or reviewing more than a few lines of code. Do not use it
    for quick lookups you can do with your own tools, for small talk, or for requests to
    change, delete or run something (the cloud model can only read, like you).
    """

    name = "escalate_to_cloud"
    level = PermissionLevel.CLOUD
    Params = EscalateParams
    sends_out = True

    def __init__(self, service: CloudService) -> None:
        self.service = service

    def describe(self, params: EscalateParams) -> tuple[str, list[tuple[str, str]]]:
        return self.service.describe(self._prepare(params), reason=params.reason)

    def run(self, params: EscalateParams) -> ToolResult:
        return _run(self.service, self._prepare(params))

    def _prepare(self, params: EscalateParams) -> CloudRequest:
        return self.service.prepare(params.task, folders=params.folders)


class CloudCommandParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    task: str = Field(min_length=1, max_length=MAX_TASK_CHARS)
    mode: str | None = None
    folders: list[str] = Field(default_factory=list, max_length=MAX_FOLDERS)
    model: str | None = Field(default=None, max_length=64)
    budget_usd: float | None = None
    new_session: bool = False
    brain: str | None = Field(default=None, max_length=32)
    note: str | None = Field(default=None, max_length=6000)  # how to answer (the persona); set by the core, not typed
    workdir: str | None = Field(default=None, max_length=4096)  # full mode: the user's current folder


class CloudCommand(Tool):
    """The user's own /cloud command: send a task straight to the cloud brain."""

    name = "cloud"
    level = PermissionLevel.CLOUD
    Params = CloudCommandParams

    def __init__(self, service: CloudService) -> None:
        self.service = service

    def describe(self, params: CloudCommandParams) -> tuple[str, list[tuple[str, str]]]:
        return self.service.describe(self._prepare(params))

    def run(self, params: CloudCommandParams) -> ToolResult:
        return _run(self.service, self._prepare(params))

    def preapproved(self, params: CloudCommandParams) -> bool:
        """The user's own request to a brain whose profile says it need not be asked about."""
        return self._prepare(params).preapproved

    def _prepare(self, params: CloudCommandParams) -> CloudRequest:
        return self.service.prepare(
            params.task,
            mode=params.mode,
            folders=params.folders,
            model=params.model,
            budget_usd=params.budget_usd,
            new_session=params.new_session,
            by_user=True,  # the user typed this: they may share a local-only folder themselves
            brain=params.brain,
            note=params.note,
            workdir=Path(params.workdir) if params.workdir else None,
        )


def _run(service: CloudService, request: CloudRequest) -> ToolResult:
    result: CloudResult = service.execute(request)
    if not result.ok:
        raise ToolError(result.error_code or "cloud_error", result.text)
    return ToolResult(
        data={"answer": result.text, "source": "cloud"},
        audit={
            "mode": request.mode,
            "model": result.model or request.model,
            "session_id": result.session_id,
            "cost_usd": result.cost_usd,
            "turns": result.turns,
            "denials": result.denials,
            "answer_chars": len(result.text),
        },
        final_answer=result.text,
    )
