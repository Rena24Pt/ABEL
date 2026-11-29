"""Memory tools: ``remember`` saves one short fact about the user, ``forget`` removes one.

Both change what Mr. Kiri knows in every later conversation, so both show the user the exact
text and ask for a yes. The rules of what may be a fact (one short line, no secrets) are in
``kiri_core.memory``; anything that can be refused is refused before the user is asked.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from kiri_core.memory import MAX_FACT_CHARS, Memory, MemoryError_, clean_fact
from kiri_core.tools.base import PermissionLevel, Tool, ToolError, ToolResult


class RememberParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    fact: str = Field(min_length=1, max_length=MAX_FACT_CHARS * 4,
                      description="One short sentence about the user, e.g. 'The user's cat is called Miso.'")  # fmt: skip


class Remember(Tool):
    """Remember one lasting fact about the user (their name, a preference, how they like things done,
    something about their life or setup) so you know it in every later conversation. The user is shown
    the exact sentence and asked for a yes first, so call this straight away when they say "remember
    that ..." or tell you something lasting about themselves. One short sentence per call. Never a
    password, key or token, and never the contents of a file. For things to write down (a to-do, a
    meeting, a thought), use add_note instead.
    """

    name = "remember"
    level = PermissionLevel.CHANGE
    Params = RememberParams

    def __init__(self, memory: Memory) -> None:
        self.memory = memory

    def describe(self, params: RememberParams) -> tuple[str, list[tuple[str, str]]]:
        return "Remember this about you?", [("Fact", self._plan(params)), ("Kept", "on this PC, until you remove it (/memory)")]

    def run(self, params: RememberParams) -> ToolResult:
        self._plan(params)
        try:
            fact = self.memory.add(params.fact)
        except MemoryError_ as exc:
            raise ToolError(exc.code, str(exc)) from None
        return ToolResult(data={"remembered": True, "number": fact.id}, audit={"fact": fact.id, "chars": len(fact.text)})

    def _plan(self, params: RememberParams) -> str:
        try:
            plain = clean_fact(params.fact)
        except MemoryError_ as exc:
            raise ToolError(exc.code, str(exc)) from None
        if any(f.text.casefold() == plain.casefold() for f in self.memory.facts()):
            raise ToolError("already_known", "I already remember that.")
        return plain


class ForgetParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    number: int = Field(ge=1, le=2**31, description="The number of the fact to remove, as shown in the list of what you know about the user.")


class Forget(Tool):
    """Remove one fact from what you remember about the user, by its number (the number in square
    brackets in the list of what you know about them). The user is shown the fact and asked for a yes
    first, so call this straight away when they ask you to forget something or say a fact is wrong.
    """

    name = "forget"
    level = PermissionLevel.CHANGE
    Params = ForgetParams

    def __init__(self, memory: Memory) -> None:
        self.memory = memory

    def describe(self, params: ForgetParams) -> tuple[str, list[tuple[str, str]]]:
        return "Forget this?", [("Fact", self._find(params).text)]

    def run(self, params: ForgetParams) -> ToolResult:
        self._find(params)
        try:
            fact = self.memory.forget(params.number)
        except MemoryError_ as exc:
            raise ToolError(exc.code, str(exc)) from None
        return ToolResult(data={"forgotten": True, "number": fact.id}, audit={"fact": fact.id})

    def _find(self, params: ForgetParams):
        try:
            return self.memory.get(params.number)
        except MemoryError_ as exc:
            raise ToolError(exc.code, str(exc)) from None
