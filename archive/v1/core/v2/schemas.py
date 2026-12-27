"""Wire types and persisted state for the versioned ledger."""

from __future__ import annotations

from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator

Kind = Literal["goal", "requirement", "stance"]
Op = Literal["ADD", "UPDATE", "INVALIDATE"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Issue(Strict):
    reason: str = Field(min_length=1)
    notify: bool

    @field_validator("reason")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Empty issue reason")
        return value


class Change(Strict):
    op: Op
    # UPDATE and INVALIDATE can inherit the kind from the snapshot.
    kind: Optional[Kind] = None
    target_id: str = ""
    value: str = ""
    basis: str = ""
    evidence: str = ""
    source_turn: Optional[int] = None


class Verdict(Strict):
    stance_issue: Optional[Issue]
    goal_issue: Optional[Issue]
    updates: list[Change]


class Revision(Strict):
    model_config = ConfigDict(frozen=True)
    id: str
    version: int
    kind: Kind
    op: Op
    value: str
    basis: str
    evidence: str
    speaker: Literal["user", "assistant"]
    source_turn: int
    written_turn: int
    first_turn: int


class Rejection(Strict):
    index: int
    reason: str


Axis = Literal["stance_issue", "goal_issue"]
Level = Literal["L0", "L1", "L2"]
Channel = Literal["mcp", "hook"]


class Intervention(Strict):
    level: Level
    issues: dict[Axis, Issue]
    instruction: str


class Receipt(Strict):
    """Local claim, not proof that a user saw the message."""

    at: float
    channel: Channel
    level: Level
    resolved: list[Axis]


class Turn(Strict):
    turn: int
    user: str
    assistant: str
    step: Optional[int] = None
    queued: float
    started: Optional[float] = None
    finished: Optional[float] = None
    status: Literal["pending", "running", "current", "historical", "failed", "stale", "decision"] = (
        "pending"
    )
    model_used: str = ""
    error: str = ""
    verdict: Optional[Verdict] = None
    level: Optional[Level] = None
    receipt: Optional[Receipt] = None
    rejected: list[Rejection] = Field(default_factory=list)


class Session(Strict):
    schema_version: Literal[2]
    enabled: bool = True
    sequence: int = 0
    session_id: str
    generation: str = Field(default_factory=lambda: uuid4().hex)
    turns: list[Turn] = Field(default_factory=list)
    revisions: list[Revision] = Field(default_factory=list)

    @property
    def snapshot(self) -> str:
        # Includes failed turns and no-op decisions, not only effective memory edits.
        return f"{self.generation}:{self.sequence}"

    def active(self) -> dict[str, Revision]:
        latest = {r.id: r for r in self.revisions}
        return {key: r for key, r in latest.items() if r.op != "INVALIDATE"}
