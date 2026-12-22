"""Private, synthetic contracts. These are deliberately not provider wire schemas."""

from __future__ import annotations

import json
from typing import Annotated, Literal

from pydantic import Field, model_validator

from abel_core import agents, compose
from abel_core.desk_store import DeskError
from abel_core.run_inputs import Create, Input, Number, Receipt, Scope, Ticket, Token
from abel_core.run_resources import DAY

MANUAL = "Inspect the exact session and reconcile outstanding work before a new owner decision."
Capability = Literal["start", "submit", "observe", "reply", "interrupt", "history", "resume", "usage"]
Consumer = Literal["run", "chat", "summary", "cloud", "escalation", "teaching"]
CONSUMERS = frozenset(("run", "chat", "summary", "cloud", "escalation", "teaching"))


def check(ok, code):
    if not ok:
        raise DeskError(code, f"{code}. {MANUAL}")


class Profile(Input):
    role: Literal["worker", "reviewer", "investigation", "advisor", "cloud"]
    provider: Token
    account: Token
    model: Token
    effort: Token
    mode: Literal["app", "headless", "terminal"]
    version: Token


class Structured(Input):
    """The harness attests to these facts independently of the response stream."""
    profile: Profile
    valid_until: Number
    quota: int | None = Field(ge=0, le=1_000_000)
    reset: Number
    included_only: bool

    def require(self, feature: Capability):
        p = self.profile
        supported = {
            ("app", "fixture_1"): {"start", "submit", "observe", "reply", "interrupt", "history", "resume", "usage"},
            ("headless", "fixture_1"): {"start", "submit", "observe", "usage"},
        }.get((p.mode, p.version), set())
        check(feature in supported and (p.mode == "headless") == (p.role == "reviewer"), "unsupported")
        if feature == "reply":
            check(p.role == "worker", "unsupported")


class Opaque(Input):
    profile: Profile

    def require(self, feature: Capability):
        check(self.profile.mode == "terminal" and self.profile.version == "fixture_1"
              and feature == "start", "unsupported")

    def draft(self, text: str) -> str:
        """Return a Manual draft. No paste or Enter, even after an apparent success."""
        text = compose.checked(text)
        check(len(text.encode()) <= agents.MAX_FIRST, "too_long")
        return text


class Cutover(Input):
    """A trusted fixture attests a clean UTC boundary and exclusive writer coverage."""
    boundary: Number
    joined: frozenset[Consumer]
    outstanding: int = Field(ge=0)
    legacy_stopped: bool

    def check(self, now):
        check(self.legacy_stopped and self.outstanding == 0 and self.joined == CONSUMERS
              and self.boundary % DAY == 0 and self.boundary <= now, "cutover_pending")


class Assignment(Scope):
    profile: Profile
    boundary: Number
    consumer: Consumer = "run"
    resume: Token | None = None  # exact previous turn effect, never a 'last' selector

    @model_validator(mode="after")
    def consistent(self):
        if (self.profile.role != self.role or (self.transport == "opaque") != (self.profile.mode == "terminal")
                or (self.role == "cloud") != (self.consumer != "run")
                or (self.role == "cloud" and self.transport == "opaque")):
            raise ValueError("Inconsistent fixture selection.")
        return self


class Start(Create):
    scope: Assignment


class Delivery(Receipt):
    request: Token
    reported: Profile | None  # process-only receipts make no model claim


class Progress(Input):
    kind: Literal["executing", "retry", "rerouted"]


class Item(Input):
    kind: Literal["item_started", "item_ended", "soft_denied", "write_declined"]
    item: Token
    operation: Literal["inspect_fixture", "read_fixture", "write_fixture"]


class Permission(Input):
    kind: Literal["permission"]
    rpc: Number
    item: Token
    operation: Literal["inspect_fixture", "read_fixture"]


class Usage(Input):
    kind: Literal["usage"]
    inputs: int = Field(ge=0, le=10**9)
    outputs: int = Field(ge=0, le=10**9)


class End(Input):
    kind: Literal["completed", "failed", "interrupted"]


class Frame(Input):
    ticket: Ticket
    request: Token
    turn: Token
    reported: Profile
    event: Token
    sequence: int = Field(ge=1, le=128)
    body: Annotated[Progress | Item | Permission | Usage | End, Field(discriminator="kind")]


def _unique(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Repeated field.")
    return fields


def parse(raw: bytes) -> Frame | None:
    if type(raw) is not bytes or len(raw) > 8192 or not raw.endswith(b"\n") or raw.count(b"\n") != 1:
        return None
    try:
        return Frame.model_validate(json.loads(raw.decode("utf-8"), object_pairs_hook=_unique))
    except (ValueError, RecursionError):
        return None
