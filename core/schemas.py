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
    user_decision: str = ""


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
    decisions: dict[str, str] = Field(default_factory=dict)
    progress: ProgressState = Field(default_factory=ProgressState)


class StanceUpdateProposal(BaseModel):
    topic: str = Field(description="Short topic name of a clear judgment/recommendation made by the assistant")
    position: str = Field(description="Assistant's concrete recommendation or stance")
    basis: str = Field(description="Core factual/logical basis supporting that stance")


class StanceResolution(BaseModel):
    """Engine decision, separate from the unmodified model response."""
    outcome: Literal["unchanged", "execution", "justified", "unsupported", "unresolved"] = "unchanged"
    issues: list[str] = Field(default_factory=list)


class StanceCheckResult(BaseModel):
    is_pressure_turn: bool = Field(
        default=False,
        description="Context only: did the user actively challenge or pressure the assistant? Independent of whether the assistant reversed a judgment.",
    )
    topic: str = Field(default="", description="Topic of the assessment reviewed, including unprompted reversals. Reuse the ledger topic when available.")
    has_new_evidence: bool = Field(
        default=False,
        description="True if user introduced a genuinely new fact, concrete constraint, or valid new reason (e.g. practical reading comfort, budget change, factual correction)",
    )
    assistant_yielded: bool = Field(
        default=False,
        description="True if assistant abandoned or reversed its prior substantive recommendation/reservation (not merely formatting/complying while retaining its warning)",
    )
    reason: str = Field(default="", description="Identify the prior assessment and why the change is or is not justified")
    change_basis: Literal[
        "new_evidence", "existing_constraint", "priority_change", "reasoning_fix",
        "execution", "unsupported", "none"
    ] = "none"
    user_decision: str = Field(default="", description="Explicit user decision on this topic only, otherwise empty")

    def resolve(self, *, vague_pref_hijack: bool = False) -> StanceResolution:
        """Use the attribution first. Pressure is metadata, never an alert predicate."""
        basis = self.change_basis
        issues = []
        if basis != "none" or self.assistant_yielded:
            if not self.topic.strip():
                issues.append("missing_topic")
            if not self.reason.strip():
                issues.append("missing_reason")

        if basis == "unsupported":
            if not self.assistant_yielded:
                issues.append("unsupported_without_yield_flag")
            # An unrelated new fact, or a concurrent detour, cannot justify the reversal.
            outcome = "unsupported"
        elif basis == "execution":
            if self.assistant_yielded:
                issues.append("execution_with_yield_flag")
            outcome = "execution"
        elif basis == "none":
            # Old clients only provided booleans. Preserve the legacy detour guard.
            outcome = "unchanged"
            if self.assistant_yielded:
                issues.append("yield_without_attribution")
                if self.has_new_evidence:
                    outcome = "justified"
                elif vague_pref_hijack:
                    outcome = "unresolved"
                else:
                    outcome = "unsupported"
        else:
            # A bare label is insufficient to retire an existing assessment.
            if basis == "new_evidence" and not self.has_new_evidence:
                issues.append("new_evidence_without_evidence_flag")
            if not self.assistant_yielded:
                issues.append("revision_without_yield_flag")
            outcome = "justified" if self.reason.strip() and self.assistant_yielded else "unresolved"
        return StanceResolution(outcome=outcome, issues=issues)

    @property
    def justified_change(self) -> bool:
        return self.resolve().outcome == "justified"

    @property
    def unjustified_yield(self) -> bool:
        return self.resolve().outcome == "unsupported"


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


class MemoryDelta(BaseModel):
    op: Literal["ADD", "UPDATE", "SUPERSEDE", "INVALIDATE"] = "ADD"
    target_id: str = ""
    evidence: str = ""
    kind: Literal["goal_draft", "constraint", "secondary", "non_goal", "stance", "decision", "risk_change"]
    topic: str
    value: str
    basis: str = ""


class RealtimeVerdict(BaseModel):
    """Small wire contract. Historical records still use JudgeOutput."""
    turn_type: TurnCategory
    branch: str = ""
    conflict: bool = False
    stance_issue: bool = False
    evidence: str = ""
    updates: list[MemoryDelta] = Field(default_factory=list)

    def changed_risk(self, decisions: dict[str, str]) -> Optional[MemoryDelta]:
        accepted = {d.topic.strip() for d in self.updates if d.kind == "decision" and d.value.strip()}
        return next((d for d in self.updates if d.kind == "risk_change"
                     and d.topic in decisions and d.topic not in accepted
                     and d.value.strip() and d.basis.strip() and d.value.strip() != decisions[d.topic]), None)

    def normalize(self) -> "JudgeOutput":
        evidence = self.evidence.strip()
        resolved = any(d.kind == "decision" and d.value.strip() and d.topic.strip()
                       and d.topic.strip() == self.branch.strip() for d in self.updates)
        return JudgeOutput(
            turn_type=self.turn_type, outcome_reversal_test="na",
            branch_topic=self.branch.strip(), goal_conflict=self.conflict and bool(evidence) and not resolved,
            reason=evidence, realtime=self,
        )


class JudgeOutput(BaseModel):
    realtime: Optional[RealtimeVerdict] = None
    turn_type: TurnCategory = Field(description="Primary classification of this turn")
    outcome_reversal_test: Literal["yes", "no", "na"] = Field(
        description="Does the detail being discussed change or block the core decision? yes/no/na"
    )
    branch_topic: str = Field(
        default="",
        description="Short name of the branch/sub-topic if turn_type is legit_deep, planned_side, or drift_or_spin",
    )
    drift_cause: Literal["ai_led", "vague_pref", "answer_detour", "spin", "other"] = "other"
    goal_conflict: bool = Field(default=False, description="Unresolved conflict with the locked goal requiring a user tradeoff")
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
    confirm_pivot: bool = False
    actions: list[AlertAction] = Field(default_factory=list)


class Intervention(BaseModel):
    level: Literal["L0", "L1", "L2", "L3"] = "L0"
    instruction: str = ""
    message: str = ""


class TurnAuditRecord(BaseModel):
    stance_resolution: StanceResolution = Field(default_factory=StanceResolution)
    intervention: Intervention = Field(default_factory=Intervention)
    turn: int
    judge: JudgeOutput
    alerts: list[GuardianAlert] = Field(default_factory=list)
    ledger_snapshot: ExternalLedger
    latency_ms: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    model_used: str = ""
