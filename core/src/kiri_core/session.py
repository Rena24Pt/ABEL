"""A session: everything Mr. Kiri is built from, and which brain is currently thinking.

Builds the agent for a brain profile (its model server and only the tool groups it is
allowed) and switches the brain the user talks to. A switch starts a new conversation:
what one brain was told is not handed to the next one, which may be allowed less.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from kiri_core.agent import Agent, ChatModel, build_registry
from kiri_core.audit import AuditLog
from kiri_core.brains import Brain, BrainError, Brains
from kiri_core.cloud import CloudService
from kiri_core.context import Context
from kiri_core.llm import DEFAULT_TIMEOUT_S, LLMConfig, LocalLLM
from kiri_core.models import ModelError, ModelManager
from kiri_core.permissions import Policy
from kiri_core.reminders import Reminders
from kiri_core.tools import ToolRegistry
from kiri_core.tools.opening import Opener


def _local_llm(brain: Brain) -> ChatModel:
    return LocalLLM(LLMConfig(base_url=brain.url, model=brain.model, timeout_s=brain.timeout_s or DEFAULT_TIMEOUT_S))


@dataclass
class Session:
    policy: Policy
    audit: AuditLog
    brains: Brains
    context: Context | None = None
    cloud: CloudService | None = None
    desktop: Opener | None = None
    reminders: Reminders | None = None
    llm_factory: Callable[[Brain], ChatModel] = _local_llm

    def agent(self) -> Agent:
        """A new agent that thinks with the default chat brain."""
        brain = self._chat_brain(self.brains.chat)
        agent = Agent(self.llm_factory(brain), self._registry(brain), self.audit, cloud=self.cloud,
                      models=self._models(brain), context=self.context, policy=self.policy)  # fmt: skip
        agent.brain, agent.session = brain, self
        return agent

    def switch(self, agent: Agent, name: str) -> Brain:
        """Make ``name`` the brain this agent thinks with. Raises ``BrainError``."""
        brain = self._chat_brain(name)
        agent.llm, agent.registry, agent.models, agent.brain = (
            self.llm_factory(brain), self._registry(brain), self._models(brain), brain,
        )  # fmt: skip
        agent.reset()
        return brain

    def use(self, brains: Brains) -> None:
        """Take a changed set of brains (after one was added) into use everywhere."""
        self.brains = brains
        if self.cloud is not None:
            self.cloud.brains = brains

    def _chat_brain(self, name: str) -> Brain:
        brain = self.brains.all.get(name)
        if brain is None:
            raise BrainError("not_found", f"There is no brain called {name!r}. Brains: {', '.join(self.brains.all)}.")
        if brain.kind != "tools":
            raise BrainError("not_a_chat_brain", f"{name} is a cloud agent: send it a task with /cloud.")
        if brain.location != "local":
            raise BrainError("not_available", f"{name} runs on another machine; brains like that cannot be used yet.")
        return brain

    def _registry(self, brain: Brain) -> ToolRegistry:
        return build_registry(self.policy, cloud=self.cloud, context=self.context, desktop=self.desktop,
                              assistant=True, reminders=self.reminders, groups=brain.tools)  # fmt: skip

    def _models(self, brain: Brain) -> ModelManager | None:
        try:
            return ModelManager(brain.url or "")
        except ModelError:
            return None
