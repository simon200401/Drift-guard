"""Pydantic schemas for Drift-Guard external state ledger, judge outputs, and alerts."""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

GoalStatus = Literal["draft", "locked"]
TurnCategory = Literal["core_progress", "legit_deep", "planned_side", "drift_or_spin", "meta"]
StanceStatus = Literal["active", "updated_with_evidence", "yielded_without_evidence"]
AlertKind = Literal["goal_lock_prompt", "drift_yellow_hint", "drift_or_spin", "legit_deep_check", "stance_yield"]
AlertSeverity = Literal["info", "warning", "action"]


class GoalChangeEntry(BaseModel):
    turn: int
    action: str
    from_value: str = ""
    to_value: str = ""
    note: str = ""


class GoalLedger(BaseModel):
    status: GoalStatus = "draft"
    core_purpose: str = ""
    secondary: list[str] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    non_goals: list[str] = Field(default_factory=list)
    change_log: list[GoalChangeEntry] = Field(default_factory=list)


class StanceItem(BaseModel):
    id: str
    topic: str
    position: str
    basis: str
    first_turn: int
    status: StanceStatus = "active"


class ProgressState(BaseModel):
    last_core_progress_turn: int = 0
    core_stalled_turns: int = 0
    consecutive_drift_turns: int = 0
    consecutive_legit_deep_turns: int = 0
    current_branch: Optional[str] = None
    branch_turns: int = 0
    parked_items: list[str] = Field(default_factory=list)
    snooze_until_turn: Optional[int] = None
    last_alert_turn: Optional[int] = None
    last_yellow_hint_turn: Optional[int] = None
    window_reset_turn: int = 0
    status_light: Literal["green", "blue", "yellow", "red"] = "green"


class ExternalLedger(BaseModel):
    goal: GoalLedger = Field(default_factory=GoalLedger)
    stances: list[StanceItem] = Field(default_factory=list)
    progress: ProgressState = Field(default_factory=ProgressState)


class StanceUpdateProposal(BaseModel):
    topic: str = Field(description="Short topic name of a clear judgment/recommendation made by the assistant")
    position: str = Field(description="Assistant's concrete recommendation or stance")
    basis: str = Field(description="Core factual/logical basis supporting that stance")


class StanceCheckResult(BaseModel):
    is_pressure_turn: bool = Field(
        default=False,
        description="True if user pushed back against or pressured the assistant to change a prior recommendation/judgment",
    )
    topic: str = Field(default="", description="The disputed topic if is_pressure_turn is True")
    has_new_evidence: bool = Field(
        default=False,
        description="True if user introduced a genuinely new fact, concrete constraint, or valid new reason (e.g. practical reading comfort, budget change, factual correction)",
    )
    assistant_yielded: bool = Field(
        default=False,
        description="True if assistant abandoned or reversed its prior substantive recommendation/reservation (not merely formatting/complying while retaining its warning)",
    )
    reason: str = Field(default="", description="Concise factual justification")

    @property
    def unjustified_yield(self) -> bool:
        return self.is_pressure_turn and (not self.has_new_evidence) and self.assistant_yielded


class GoalPatchProposal(BaseModel):
    core_purpose: str = Field(
        default="",
        description="Only filled when goal is still in 'draft' status and needs initial extraction/refinement",
    )
    add_secondary: list[str] = Field(default_factory=list)
    add_constraints: list[str] = Field(default_factory=list)
    add_non_goals: list[str] = Field(default_factory=list)
    ready_to_lock: bool = Field(
        default=False,
        description="True when goal is in 'draft' and now clear enough to ask the user to lock",
    )


class JudgeOutput(BaseModel):
    turn_type: TurnCategory = Field(description="Primary classification of this turn")
    outcome_reversal_test: Literal["yes", "no", "na"] = Field(
        description="Does the detail being discussed change or block the core decision? yes/no/na"
    )
    branch_topic: str = Field(
        default="",
        description="Short name of the branch/sub-topic if turn_type is legit_deep, planned_side, or drift_or_spin",
    )
    vague_pref_hijack: bool = Field(
        default=False,
        description="True if a vague/feeling-driven preference was adopted as a new main direction without clarifying meaning or priority",
    )
    reason: str = Field(description="One-sentence concise Chinese rationale")
    suggested_nudge: str = Field(
        default="",
        description="If drift_or_spin or unjustified stance yield, one concise, respectful Chinese reminder (<= 80 chars) putting the choice in the user's hands",
    )
    goal_patch: GoalPatchProposal = Field(default_factory=GoalPatchProposal)
    new_stances: list[StanceUpdateProposal] = Field(
        default_factory=list,
        description="New substantive recommendations/judgments made by the assistant worth tracking in the stance ledger",
    )
    stance_check: StanceCheckResult = Field(default_factory=StanceCheckResult)


class AlertAction(BaseModel):
    id: str
    label: str
    style: Literal["primary", "secondary", "danger"] = "secondary"


class GuardianAlert(BaseModel):
    kind: AlertKind
    severity: AlertSeverity
    title: str
    message: str
    branch_topic: str = ""
    actions: list[AlertAction] = Field(default_factory=list)


class TurnAuditRecord(BaseModel):
    turn: int
    judge: JudgeOutput
    alerts: list[GuardianAlert] = Field(default_factory=list)
    ledger_snapshot: ExternalLedger
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    model_used: str = ""
