"""Bounded inputs for the private Python fixture. No wire protocol or provider."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from abel_core.outgoing import find_secrets

Token = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
Number = Annotated[int, Field(ge=1, le=2**53 - 1)]
Text = Annotated[str, Field(min_length=1, max_length=1024)]


class Input(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", revalidate_instances="always",
                              hide_input_in_errors=True)


class Scope(Input):
    goal: Text
    constraints: Text
    output: Text
    check: Text
    role: Literal["worker", "reviewer", "cloud"] = "worker"
    transport: Literal["structured", "opaque"] = "structured"
    checkout: Token  # The fixture must identify the checkout it is reserving.
    maximum: int = Field(ge=0, le=1_000_000)
    duration_ms: int = Field(ge=1, le=86_400_000)

    @field_validator("goal", "constraints", "output", "check")
    @classmethod
    def plain(cls, value):
        if not value.isprintable() or not value.strip() or find_secrets(value):
            raise ValueError("Unsafe fixture input.")
        return value


class Request(Input):
    request: Token
    project: Number


class Create(Request):
    scope: Scope


class Selected(Request):
    run: Token
    version: Number


class Decide(Selected):
    challenge: Token
    digest: Token
    yes: bool


class Cancel(Selected):
    action: Literal["cancel", "revoke", "abandon"] = "cancel"


class ReviewAgain(Selected):
    """Ask for a fresh review card on the same input after a proven exit."""


class Ticket(Input):
    run: Token
    attempt: Number
    launch: Token
    connection: Token
    epoch: Number
    effect: Token
    operation: Literal["thread", "turn", "launch", "reply", "stop"]
    thread: Token | None
    turn: Token | None
    process: Token | None
    binding: Annotated[str, Field(max_length=1024)] | None


class Receipt(Input):
    ticket: Ticket
    identity: Token | None = None


class Question(Input):
    ticket: Ticket
    rpc: Number
    item: Token
    operation: Literal["inspect_fixture", "read_fixture"]


class Observation(Input):
    ticket: Ticket
    event: Token
    target: Token | None = None
    kind: Literal["completed", "failed", "interrupted", "incomplete", "exit", "writers_gone",
                  "disconnected", "gap", "settle"]
    cents: int | None = Field(default=None, ge=0, le=1_000_000)
    partial: str = Field(default="", max_length=4096)
