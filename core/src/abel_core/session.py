"""A session: everything ABEL is built from, and which brain is currently thinking.

Builds the agent for a brain profile (its model server and only the tool groups it is
allowed) and switches the brain the user talks to. A switch starts a new conversation:
what one brain was told is not handed to the next one, which may be allowed less.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from abel_core.agent import Agent, ChatModel, build_registry
from abel_core.audit import AuditLog
from abel_core.brains import Brain, BrainError, Brains
from abel_core.cloud import CloudService
from abel_core.context import Context
from abel_core.keys import read_key
from abel_core.llm import DEFAULT_TIMEOUT_S, LLMConfig, LocalLLM
from abel_core import persona
from abel_core.chats import Chats
from abel_core.memory import Memory
from abel_core.models import ModelError, ModelManager
from abel_core.permissions import PathDenied, Policy
from abel_core.reminders import Reminders
from abel_core.tools import ToolRegistry
from abel_core.tools.base import ConfirmRequest, PermissionLevel
from abel_core.tools.opening import Opener


@dataclass
class Session:
    policy: Policy
    audit: AuditLog
    brains: Brains
    context: Context | None = None
    cloud: CloudService | None = None
    desktop: Opener | None = None
    reminders: Reminders | None = None
    memory: Memory | None = None  # what is remembered about the user; brains on this machine only
    chats: Chats | None = None  # saved chats and their folders
    llm_factory: Callable[[Brain], ChatModel] | None = None  # tests put a scripted model here
    keys_path: Path | None = None  # the API keys file; None: the default one
    _asked: set[str] = field(default_factory=set)  # remote brains the user said yes to since the start
    switch_wanted: str | None = None  # the model's switch_brain tool was approved: done after the answer
    _current: str | None = None  # the brain the agent thinks with now

    # --- what the switch_brain tool needs (tools/brain.py) -----------------------------------------

    def chat_brains(self) -> dict[str, Brain]:
        return {name: brain for name, brain in self.brains.all.items() if brain.kind == "tools"}

    def current_brain(self) -> str | None:
        return self._current

    def default_brain(self) -> str:
        return self.brains.chat

    def stand_in(self) -> str | None:
        return getattr(self.brains, "rest", None)

    def must_ask(self, brain: Brain) -> bool:
        return self._must_ask(brain)

    def check_usable(self, brain: Brain) -> None:
        """Raises ``BrainError`` when the brain cannot be used (its key is not stored)."""
        self._key(brain)

    def agent(self) -> Agent:
        """A new agent that thinks with the default chat brain."""
        brain = self._chat_brain(self.brains.chat)
        if brain.location != "local":
            raise BrainError(
                "not_available",
                f"ABEL starts on a brain on this machine, and {brain.name} is on another one. "
                "Make a local brain the default, then choose that one with /brain NAME.",
            )
        agent = Agent(self._llm(brain, self._key(brain)), self._registry(brain), self.audit, cloud=self.cloud,
                      models=self._models(brain), context=self.context, policy=self.policy)  # fmt: skip
        agent.brain, agent.session = brain, self
        self._current = brain.name
        agent.memory = self.memory
        agent.chats = self.chats
        agent.persona = persona.prompt(self.policy.address)  # the same manner whichever brain speaks
        return agent

    def switch(self, agent: Agent, name: str, *, asked: bool = False) -> Brain:
        """Make ``name`` the brain this agent thinks with. Raises ``BrainError``.

        A brain on another machine is used only after the user's yes: from then on what they type
        and what its tools read is sent there. ``asked``: that yes was just given (to the card of
        the ``switch_brain`` tool, which shows the same), so it is not asked for twice.
        """
        brain = self._chat_brain(name)
        api_key = self._key(brain)  # first: a brain whose key is missing is refused before anything is asked
        if asked and brain.location != "local":
            self._asked.add(brain.name)
        elif brain.location != "local" and self._must_ask(brain):
            self._confirm_remote(agent, brain)
            self._asked.add(brain.name)
        agent.end_conversation()  # noted by the brain that had the conversation, before it is replaced
        llm = self._llm(brain, api_key)
        agent.off_machine = brain.location != "local"
        agent.memory = self.memory if brain.location == "local" else None
        agent.llm, agent.registry, agent.models, agent.brain = llm, self._registry(brain), self._models(brain), brain
        self._current = brain.name
        agent.model_reported = None  # another backend: its own answers will say which model it is
        agent._before_folder = None  # chosen now: a new conversation stays on it
        agent.reset()
        return brain

    def _key(self, brain: Brain) -> str | None:
        """The brain's API key, if it uses one. Raises ``BrainError`` when it is not stored."""
        return read_key(brain.key, self.keys_path) if brain.key else None

    def _llm(self, brain: Brain, api_key: str | None) -> ChatModel:
        if self.llm_factory is not None:
            return self.llm_factory(brain)
        # On this machine the core never picks a model: it uses the loaded one, and with none loaded
        # it brings back the one the user had last (remembered next to the audit log). A provider's
        # server manages its own models.
        local = brain.location == "local"
        last = self.audit.path.parent / "last-model" if local else None
        kept = self.audit.path.parent / "server.json" if local else None
        return LocalLLM(LLMConfig(base_url=brain.url or "", model=brain.model, timeout_s=brain.timeout_s or DEFAULT_TIMEOUT_S,
                                  api_key=api_key, require_loaded=local, last_model_file=last, sampling_file=kept))  # fmt: skip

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
        return brain

    @staticmethod
    def _confirm_remote(agent: Agent, brain: Brain) -> None:
        encrypted = (brain.url or "").lower().startswith("https://")
        request = ConfirmRequest(
            id=uuid.uuid4().hex[:8],
            action="use_remote_brain",
            level=PermissionLevel.CLOUD,
            summary=f"Talk to {brain.name}, a brain on another machine?",
            details=(
                ("Brain", brain.name),
                ("Address", brain.url or ""),
                ("Connection", "encrypted (https)" if encrypted
                 else "not encrypted (http): others on the network path could read it"),
                ("Cost", "not known: no prices are set for this brain, so it is not counted in the budget"
                 if brain.usd_per_mtok_in is None
                 else f"${brain.usd_per_mtok_in:g} in / ${brain.usd_per_mtok_out:g} out per million tokens, "
                      "counted in your daily budget"),
                ("Sent there", "everything you type, and whatever its tools read for it"),
                ("Kept here", "local-only folders, the system map, and anything shaped like a secret"),
            ),
        )  # fmt: skip
        if agent.confirmer is None or agent.confirmer.confirm(request) is not True:
            raise BrainError("declined", f"Not switched: {brain.name} is on another machine and needs your yes.")

    def _must_ask(self, brain: Brain) -> bool:
        """Is the user asked before this (remote) brain is talked to? By its own profile: every time,
        once since ABEL started, or never."""
        return brain.ask == "always" or (brain.ask == "session" and brain.name not in self._asked)

    def _policy(self, brain: Brain) -> Policy:
        """What this brain's tools may read. Off this machine, local-only folders are closed unless
        the profile opens them; a profile's own list of folders narrows it further."""
        policy = self.policy if brain.location == "local" or brain.local_only else self.policy.off_machine()
        if brain.folders:
            try:
                policy = policy.limited_to(brain.folders)
            except PathDenied as exc:
                raise BrainError("bad_config", f"The brain {brain.name} lists a folder it may not read ({exc.code}).") from None
        return policy

    def _registry(self, brain: Brain) -> ToolRegistry:
        policy = self._policy(brain)
        # Memory is for brains on this machine: one elsewhere neither sees the facts nor saves any.
        memory = self.memory if brain.location == "local" else None
        # Changing brains by asking is only on offer when there is another chat brain to change to.
        switcher = self if len(self.chat_brains()) > 1 else None
        return build_registry(policy, cloud=self.cloud, context=self.context, desktop=self.desktop,
                              assistant=True, reminders=self.reminders, groups=brain.tools, memory=memory, brains=switcher)  # fmt: skip

    def _models(self, brain: Brain) -> ModelManager | None:
        if brain.location != "local":
            return None  # /model manages this machine's server only
        try:
            return ModelManager(brain.url or "")
        except ModelError:
            return None
