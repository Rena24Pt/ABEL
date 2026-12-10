"""Changing which brain she thinks with, when the user asks for it in plain words.

"Switch to the cloud", "go back to the local model": the model calls ``switch_brain``. The user is
shown where the brain is and asked first, always (it is the model that proposes it). Nothing is
sent anywhere by the switch itself: the conversation starts fresh on the new brain, and from then
on what the user types, and what that brain's tools read, goes to it.

The switch is not made inside the tool (the brain that is answering cannot be replaced while it
answers): the tool only notes what is wanted, and the interface makes the change once the answer
is out.
"""

from __future__ import annotations

from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from abel_core.brains import Brain, BrainError
from abel_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult


class Brains(Protocol):
    """What the tool needs of the session: the chat brains, which one is in use, and a place to
    leave the wish."""

    switch_wanted: str | None

    def chat_brains(self) -> dict[str, Brain]: ...
    def current_brain(self) -> str | None: ...
    def default_brain(self) -> str: ...
    def stand_in(self) -> str | None: ...
    def check_usable(self, brain: Brain) -> None: ...
    def must_ask(self, brain: Brain) -> bool: ...


class SwitchBrainParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    brain: str = Field(
        min_length=1, max_length=40, pattern=r"^[A-Za-z][A-Za-z0-9_-]*$",
        description='Which brain: "local" (the one on this computer), "cloud" (the one on another machine), or a brain\'s own name.',
    )  # fmt: skip


class SwitchBrain(Tool):
    """Change which brain you think with, when the user asks you to switch: "use the cloud",
    "change to local mode", "go back to the local model", "switch to NAME". Pass "local", "cloud" or
    the brain's name. The user is asked first. The change happens right after your answer and starts
    a fresh conversation, so say in one short line that you are switching. Never call this unless
    the user asked for a different brain or model.
    """

    gives_content = False  # names, sizes or "started": nothing read from a file or a page

    name = "switch_brain"
    level = PermissionLevel.CHANGE
    Params = SwitchBrainParams

    def __init__(self, brains: Brains) -> None:
        self.brains = brains

    def describe(self, params: SwitchBrainParams) -> tuple[str, list[tuple[str, str]]]:
        brain = self._find(params.brain)
        details = [("Brain", brain.name)]
        if brain.location == "local":
            details.append(("Where", "on this machine"))
        else:
            # The same things the /brain command shows before a remote brain is used, in short lines.
            encrypted = (brain.url or "").lower().startswith("https://")
            details += [("Where", f"another machine: {_host(brain.url)}"), ("Connection", "encrypted" if encrypted else "NOT encrypted"),
                        ("Sent there", "what you type and what its tools read")]  # fmt: skip
        if brain.model:
            details.append(("Model", brain.model))
        details.append(("Conversation", "starts fresh; this one is not sent"))
        return "Think with this brain from now on?", details

    def quiet(self, params: SwitchBrainParams) -> bool:
        """No question for going to a brain on this machine (nothing leaves it), nor for a cloud
        brain whose own profile says it need not ask."""
        brain = self._find(params.brain)
        return brain.location == "local" or not self.brains.must_ask(brain)

    def run(self, params: SwitchBrainParams) -> ToolResult:
        brain = self._find(params.brain)
        self.brains.switch_wanted = brain.name
        return ToolResult(data={"switching_to": brain.name, "when": "right after this answer"}, audit={"brain": brain.name})

    def _find(self, word: str) -> Brain:
        """The brain that word means. Refuses what cannot be switched to, before the user is asked."""
        found = self.brains.chat_brains()
        key = word.lower()
        if key == "local":
            name = self.brains.default_brain()
        elif key == "cloud":
            remote = [b.name for b in found.values() if b.location != "local"]
            preferred = self.brains.stand_in()
            if not remote:
                raise ToolError("not_found", "There is no cloud brain to chat with. One is added with /brain add.")
            if len(remote) > 1 and preferred not in remote:
                raise ToolError("ambiguous", f"There are several cloud brains: {', '.join(remote)}. Ask the user which one.")
            name = preferred if preferred in remote else remote[0]
        else:
            name = next((n for n in found if n.lower() == key), "")
        brain = found.get(name)
        if brain is None:
            raise ToolError("not_found", f"There is no chat brain called {word!r}. The chat brains are: {', '.join(found)}.")
        if brain.name == self.brains.current_brain():
            raise ToolError("unchanged", f"You are already thinking with {brain.name}.")
        try:
            self.brains.check_usable(brain)
        except BrainError as exc:
            raise ToolError(exc.code, str(exc)) from None
        return brain


def _host(url: str | None) -> str:
    """The server's name from its address, for the card: never the path or anything after it."""
    text = (url or "").split("://", 1)[-1].split("/", 1)[0].split("@")[-1]
    return "".join(c for c in text if c.isalnum() or c in ".-:")[:80] or "its server"
