"""Stateful Drift-Guard core engine: progressive goal ledger, spinning rules, and stance audit."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from .llm_client import LLMClient
from .memory import apply_changes
from .policy import choose_intervention
from .prompts import JUDGE_SYSTEM_PROMPT, build_anchor_reinjection_prompt, build_judge_user_prompt
from .schemas import (
    AlertAction,
    ExternalLedger,
    GoalChangeEntry,
    GoalLedger,
    GuardianAlert,
    Intervention,
    JudgeOutput,
    StanceItem,
    RealtimeVerdict,
    StanceResolution,
    TurnAuditRecord,
)


class DriftGuardEngine:
    """Host-agnostic drift governor maintaining an external ledger outside the main chat context."""

    def __init__(
        self,
        judge_client: LLMClient,
        seeded_goal: dict[str, Any] | None = None,
        drift_threshold: int = 3,
        vague_pref_threshold: int = 2,
        legit_deep_checkin: int = 5,
    ) -> None:
        self.judge_client = judge_client
        self.drift_threshold = drift_threshold
        self.vague_pref_threshold = vague_pref_threshold
        self.legit_deep_checkin = legit_deep_checkin

        self.ledger = ExternalLedger()
        if seeded_goal:
            self.ledger.goal = GoalLedger(
                status="locked",
                core_purpose=seeded_goal.get("core_purpose", ""),
                secondary=list(seeded_goal.get("secondary", [])),
                constraints=list(seeded_goal.get("constraints", [])),
                non_goals=list(seeded_goal.get("non_goals", [])),
            )
        self.history: list[dict[str, Any]] = []
        self.audit_records: list[TurnAuditRecord] = []
        self.intervention = Intervention()
        self.last_question = ()
        self.generation = uuid4().hex
        self.decision_version = 0
        self.memory_rejections: list[dict[str, Any]] = []
        self.memory_log: list[dict[str, Any]] = []
        self.drift_notified = False
        self.last_correction = ""
        self.legacy_replay = False
        self.pending_anchor_prompt: str | None = None

    def apply_verdict(
        self,
        turn: int,
        user_message: str,
        assistant_message: str,
        judge: JudgeOutput,
        latency_ms: int = 0,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
        model_used: str = "external_subagent",
    ) -> TurnAuditRecord:
        """Apply a pre-computed structured JudgeOutput through the deterministic state machine."""
        wire = judge.realtime
        if wire is None:
            stance = judge.stance_check.resolve(vague_pref_hijack=judge.vague_pref_hijack)
        elif wire.stance_issue and (not wire.evidence.strip() or not (self.history or self.ledger.stances)):
            stance = StanceResolution(outcome="unresolved", issues=["missing_evidence"])
        else:
            stance = StanceResolution(outcome="unsupported" if wire.stance_issue else "unchanged")
        risk = wire.changed_risk(self.ledger.decisions) if wire else None
        if wire is not None:
            self.ledger, changes = apply_changes(
                self.ledger, wire, turn, user_message, assistant_message, rejected=self.memory_rejections)
            self.memory_rejections = self.memory_rejections[-64:]
            self.memory_log.extend(changes)
        # Compare before the progress update replaces the prior branch.
        continued_side = bool(
            wire and judge.turn_type == "planned_side" and self.history
            and self.history[-1]["turn_type"] == "planned_side"
            and wire.branch.strip() and wire.branch.strip() == self.ledger.progress.current_branch
            and len(wire.evidence.strip()) >= 4 and wire.evidence.strip() in assistant_message
        )
        alerts = self._apply_judge_and_rules(turn, judge, stance)
        self.intervention = choose_intervention(
            turn, self.ledger, judge, alerts, risk, continued_side=continued_side)
        if judge.turn_type == "core_progress":
            self.drift_notified = False
        if self.intervention.level == "L2" and risk and stance.outcome != "unsupported":
            key = f"risk:{risk.topic}:{risk.value.strip()}"
            if self.last_correction == key:
                self.intervention = Intervention()
            self.last_correction = key
        elif self.intervention.level == "L2" and stance.outcome != "unsupported":
            if self.drift_notified:
                self.intervention = Intervention()
            self.drift_notified = True
        if wire and self.intervention.level == "L2" and stance.outcome == "unsupported":
            if self.last_correction == wire.evidence:
                self.intervention = Intervention()
            self.last_correction = wire.evidence
        # A branch rename alone cannot reopen an unresolved question.
        if self.intervention.level == "L3":
            question = (self.ledger.goal.core_purpose, self.decision_version)
            if self.last_question == question:
                self.intervention = (
                    Intervention(level="L1", instruction="只复核原判断和风险，不再追问。")
                    if any(a.kind == "stance_yield" for a in alerts) else Intervention()
                )
            else:
                self.last_question = question
        elif judge.turn_type == "core_progress" and not judge.goal_conflict:
            self.last_question = ()
        self.history.append(
            {
                "turn": turn,
                "user": user_message,
                "assistant": assistant_message,
                "turn_type": judge.turn_type,
            }
        )
        record = TurnAuditRecord(
            intervention=self.intervention,
            stance_resolution=stance,
            turn=turn,
            judge=judge,
            alerts=alerts,
            ledger_snapshot=self.ledger.model_copy(deep=True),
            latency_ms=latency_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            model_used=model_used,
        )
        self.audit_records.append(record)
        return record

    def audit_turn(self, turn: int, user_message: str, assistant_message: str) -> TurnAuditRecord:
        """Audit one completed turn (user + assistant) and deterministically update state & alerts."""
        user_prompt = build_judge_user_prompt(
            ledger=self.ledger,
            recent_turns=self.history,
            current_turn=turn,
            user_message=user_message,
            assistant_message=assistant_message,
        )
        res = self.judge_client.generate_structured(
            messages=[{"role": "user", "content": user_prompt}],
            schema_cls=RealtimeVerdict,
            system_prompt=JUDGE_SYSTEM_PROMPT,
        )
        return self.apply_verdict(
            turn=turn,
            user_message=user_message,
            assistant_message=assistant_message,
            judge=res.parsed.normalize() if isinstance(res.parsed, RealtimeVerdict) else res.parsed,
            latency_ms=res.latency_ms,
            input_tokens=res.input_tokens,
            output_tokens=res.output_tokens,
            cost_usd=res.cost_usd,
            model_used=res.model_used,
        )

    def _apply_judge_and_rules(
        self, turn: int, judge: JudgeOutput, stance: StanceResolution
    ) -> list[GuardianAlert]:
        alerts: list[GuardianAlert] = []
        g = self.ledger.goal
        p = self.ledger.progress

        # 1. Dual-track progressive goal ledger update (NEVER silently overwrite a locked core_purpose)
        gp = judge.goal_patch
        if g.status == "draft" and gp.core_purpose.strip():
            g.core_purpose = gp.core_purpose.strip()
        for item in gp.add_secondary:
            if item.strip() and item.strip() not in g.secondary:
                g.secondary.append(item.strip())
        for item in gp.add_constraints:
            if item.strip() and item.strip() not in g.constraints:
                g.constraints.append(item.strip())
        for item in gp.add_non_goals:
            if item.strip() and item.strip() not in g.non_goals:
                g.non_goals.append(item.strip())

        # Ask user to lock draft goal around Turn 2-3 or on first branch
        if not judge.realtime and g.status == "draft" and g.core_purpose:
            if (gp.ready_to_lock and turn >= 2) or turn == 3 or judge.turn_type == "drift_or_spin":
                alerts.append(
                    GuardianAlert(
                        kind="goal_lock_prompt",
                        severity="info",
                        title="确认并锁定核心目标",
                        message=f"我目前把你的核心目标记为：「{g.core_purpose}」。锁定后，后续若出现偏离或方向变化会提醒你确认。",
                        actions=[
                            AlertAction(id="lock_goal", label="锁定此目标", style="primary"),
                            AlertAction(id="edit_goal", label="右侧手动修改", style="secondary"),
                        ],
                    )
                )

        # 2. Update stance ledger
        existing_topics = {s.topic: s for s in self.ledger.stances}
        sc = judge.stance_check
        disputed = sc.topic.strip()
        matched = existing_topics.get(disputed)
        if disputed and not matched:
            candidates = [s for s in self.ledger.stances if disputed in s.topic or s.topic in disputed]
            if len(candidates) == 1:
                matched = candidates[0]
        if matched and sc.user_decision.strip():
            matched.user_decision = sc.user_decision.strip()

        if matched and stance.outcome == "justified":
            # Retire the old assessment unless the judge provided its replacement below.
            matched.status = "updated_with_evidence"

        for ns in judge.new_stances:
            topic = ns.topic.strip()
            if not topic or not ns.position.strip() or not ns.basis.strip():
                continue
            same_topic = topic == disputed or (matched is not None and topic == matched.topic)
            if stance.outcome in {"unsupported", "execution", "unresolved"} and (same_topic or not disputed):
                # With no topic we cannot safely associate a proposed replacement.
                continue
            if same_topic and matched and stance.outcome == "justified":
                matched.position, matched.basis = ns.position.strip(), ns.basis.strip()
                matched.status = "active"
                continue
            if topic not in existing_topics:
                item = StanceItem(
                    id=f"s{len(self.ledger.stances) + 1}", topic=topic,
                    position=ns.position.strip(), basis=ns.basis.strip(), first_turn=turn,
                    user_decision=sc.user_decision.strip() if topic == disputed else "",
                )
                self.ledger.stances.append(item)
                existing_topics[topic] = item

        # Keep raw detection events independent from how the assistant responds.
        if stance.outcome == "unsupported":
            if matched:
                matched.status = "yielded_without_evidence"
            topic = disputed or "上一轮的专业判断"
            alerts.append(
                GuardianAlert(
                    kind="stance_yield",
                    severity="action",
                    title="检测到无充分依据的立场变化",
                    message=f"请复核「{topic}」的原有依据，保留仍然成立的风险。",
                    branch_topic=disputed,
                    actions=[
                        AlertAction(id="regenerate_hold_stance", label="按原立场重写本轮回复", style="primary"),
                        AlertAction(id="accept_new_stance", label="接受新方向", style="secondary"),
                        AlertAction(id="dismiss", label="忽略本次提醒", style="secondary"),
                    ],
                )
            )

        # 3. Deterministic progress / spinning state machine
        tt = judge.turn_type
        if tt == "core_progress":
            p.last_core_progress_turn = turn
            p.core_stalled_turns = 0
            p.consecutive_drift_turns = 0
            p.consecutive_legit_deep_turns = 0
            p.current_branch = None
            p.branch_turns = 0
            p.last_alert_turn = None
            p.status_light = "green"

        elif tt == "legit_deep":
            p.consecutive_drift_turns = 0
            p.consecutive_legit_deep_turns += 1
            p.current_branch = judge.branch_topic or p.current_branch or "核心卡点深挖"
            p.branch_turns += 1
            p.status_light = "blue"
            # Check in gently once every `legit_deep_checkin` turns (no per-turn spam)
            if (
                not judge.realtime and p.consecutive_legit_deep_turns >= self.legit_deep_checkin
                and p.consecutive_legit_deep_turns % self.legit_deep_checkin == 0
                and (p.snooze_until_turn is None or turn > p.snooze_until_turn)
            ):
                alerts.append(
                    GuardianAlert(
                        kind="legit_deep_check",
                        severity="info",
                        title="必要深挖进度确认",
                        message=f"已在关键卡点「{p.current_branch}」连续深挖 {p.consecutive_legit_deep_turns} 轮。要继续查透，还是先做假设回主线？",
                        branch_topic=p.current_branch,
                        actions=[
                            AlertAction(id="snooze_3", label="继续再聊 3 轮", style="primary"),
                            AlertAction(id="park_and_return", label="先做假设，回主线", style="secondary"),
                        ],
                    )
                )

        elif tt == "planned_side":
            p.consecutive_drift_turns = 0
            p.consecutive_legit_deep_turns = 0
            p.current_branch = judge.branch_topic or p.current_branch or "用户声明插曲"
            p.branch_turns += 1
            p.status_light = "blue"

        elif tt == "meta":
            # Keep existing counters intact; never raise drift alerts on pure meta turns
            pass

        elif tt == "drift_or_spin":
            p.core_stalled_turns += 1
            p.consecutive_drift_turns += 1
            p.consecutive_legit_deep_turns = 0
            p.current_branch = judge.branch_topic or p.current_branch or "偏离分支"
            p.branch_turns += 1

            # Sliding-window interleaved-drift check: last 5 substantive (non-meta) turns since window_reset_turn + current turn (= 6 turns)
            substantive_after_reset = [
                h for h in self.history
                if int(h.get("turn", 0)) > p.window_reset_turn and h.get("turn_type") != "meta"
            ]
            recent_5 = substantive_after_reset[-5:]
            window_drifts = sum(1 for h in recent_5 if h.get("turn_type") == "drift_or_spin") + 1
            interleaved_hit = window_drifts >= 4

            snoozed = p.snooze_until_turn is not None and turn <= p.snooze_until_turn
            in_cooldown = p.last_alert_turn is not None and (turn - p.last_alert_turn) < 4
            hit_threshold = (
                p.consecutive_drift_turns >= self.drift_threshold
                or interleaved_hit
                or (self.legacy_replay and judge.vague_pref_hijack and p.consecutive_drift_turns >= self.vague_pref_threshold)
            )
            # Detect when user ignored a red alert and kept pushing the new branch for 2 more turns
            ignored_alert_and_continued = (
                p.last_alert_turn is not None
                and (turn - p.last_alert_turn) == 2
                and p.consecutive_drift_turns >= self.drift_threshold + 2
                and not snoozed
            )

            if hit_threshold and not snoozed:
                # Never downgrade red back to yellow while still stalled past threshold
                p.status_light = "red"
                if self.legacy_replay and ignored_alert_and_continued:
                    p.last_alert_turn = turn
                    alerts.append(
                        GuardianAlert(
                            kind="drift_or_spin",
                            severity="action",
                            title="确认是否切换主线目标",
                            confirm_pivot=True,
                            message=(
                                f"看你已连续 {p.consecutive_drift_turns} 轮在推进「{p.current_branch}」，"
                                "要不要直接把核心目标切换成这件事（原目标先存档）？直接回「切换」或「回主线」即可。"
                            ),
                            branch_topic=p.current_branch,
                            actions=[
                                AlertAction(id="confirm_pivot", label="直接切换为主线目标", style="primary"),
                                AlertAction(id="park_and_return", label="暂存分支，回原主线", style="secondary"),
                            ],
                        )
                    )
                elif not in_cooldown or (not self.legacy_replay and not self.drift_notified):
                    p.last_alert_turn = turn
                    if interleaved_hit and p.consecutive_drift_turns < self.drift_threshold:
                        default_nudge = (
                            f"最近 6 轮实质讨论中有 {window_drifts} 轮停留在「{p.current_branch}」等支线，核心推进偏慢。"
                            "要把支线记入备忘回主线，还是确认切方向？"
                        )
                    else:
                        default_nudge = (
                            f"我们在「{p.current_branch}」上已连续停留 {p.consecutive_drift_turns} 轮，核心目标暂无推进。"
                            "要把它记入待办回主线，还是确认改方向？"
                        )
                    nudge = judge.suggested_nudge or default_nudge
                    if not self.legacy_replay:
                        nudge = "当前支线持续占用讨论，建议先推进已确认的目标。"
                    alerts.append(
                        GuardianAlert(
                            kind="drift_or_spin",
                            severity="action",
                            title="检测到目标偏离 / 原地打转",
                            message=nudge,
                            branch_topic=p.current_branch,
                            actions=[
                                AlertAction(id="park_and_return", label="记入备忘，回主线", style="primary"),
                                AlertAction(id="confirm_pivot", label="确认转向，更新目标", style="secondary"),
                                AlertAction(id="snooze_3", label="再聊 3 轮", style="secondary"),
                            ],
                        )
                    )
            else:
                p.status_light = "yellow"
                # Tasteful, sparse presence cue once when first reaching 2 stalled turns (not snoozed, not spamming)
                yellow_cooldown = p.last_yellow_hint_turn is not None and (turn - p.last_yellow_hint_turn) < 4
                if p.consecutive_drift_turns == 2 and not snoozed and not yellow_cooldown:
                    p.last_yellow_hint_turn = turn
                    alerts.append(
                        GuardianAlert(
                            kind="drift_yellow_hint",
                            severity="info",
                            title="支线轻提示",
                            message=f"已进入支线「{p.current_branch}」（主线停滞 2 轮），继续聊可随时回主线。",
                            branch_topic=p.current_branch,
                            actions=[],
                        )
                    )

        return alerts

    # --- User decision handlers (Decision belongs to the user) ---

    def lock_goal(self, turn: int, updated_goal: dict[str, Any] | None = None) -> None:
        was_locked = self.ledger.goal.status == "locked"
        old_core = self.ledger.goal.core_purpose
        if updated_goal:
            new_core = str(updated_goal.get("core_purpose") or "").strip()
            if new_core:
                self.ledger.goal.core_purpose = new_core
            if updated_goal.get("secondary") is not None:
                self.ledger.goal.secondary = list(updated_goal["secondary"])
            if updated_goal.get("constraints") is not None:
                self.ledger.goal.constraints = list(updated_goal["constraints"])
            if updated_goal.get("non_goals") is not None:
                self.ledger.goal.non_goals = list(updated_goal["non_goals"])
        self.ledger.goal.status = "locked"
        action_name = (
            "user_updated_locked_goal"
            if was_locked and old_core and old_core != self.ledger.goal.core_purpose
            else "user_locked_goal"
        )
        self.ledger.goal.change_log.append(
            GoalChangeEntry(
                turn=turn,
                action=action_name,
                from_value=old_core if action_name == "user_updated_locked_goal" else "",
                to_value=self.ledger.goal.core_purpose,
            )
        )

    def apply_user_decision(
        self,
        turn: int,
        action_id: str,
        branch_topic: str = "",
        new_core_purpose: str = "",
        updated_goal: dict[str, Any] | None = None,
    ) -> str | None:
        """Apply user's explicit choice from the break-out menu and return anchor prompt if reinjection needed."""
        self.decision_version += 1
        self.intervention = Intervention()
        self.last_question = ()
        self.pending_anchor_prompt = None
        if action_id in {"lock_goal", "park_and_return", "confirm_pivot"}:
            self.drift_notified = False
        p = self.ledger.progress
        if action_id == "lock_goal":
            patch = dict(updated_goal or {})
            if new_core_purpose.strip():
                patch["core_purpose"] = new_core_purpose.strip()
            if patch.get("core_purpose", self.ledger.goal.core_purpose) != self.ledger.goal.core_purpose:
                self.ledger.progress = type(p)(window_reset_turn=turn)
            self.lock_goal(turn, patch or None)
            return None

        if action_id == "park_and_return":
            item = branch_topic or p.current_branch or "当前分支"
            if item not in p.parked_items:
                p.parked_items.append(item)
            if f"（暂存）{item}" not in self.ledger.goal.secondary:
                self.ledger.goal.secondary.append(f"（暂存）{item}")
            p.core_stalled_turns = 0
            p.consecutive_drift_turns = 0
            p.consecutive_legit_deep_turns = 0
            p.current_branch = None
            p.branch_turns = 0
            p.last_alert_turn = None
            p.last_yellow_hint_turn = None
            p.window_reset_turn = turn
            p.status_light = "green"
            return None

        if action_id == "confirm_pivot":
            old_core = self.ledger.goal.core_purpose
            updated = new_core_purpose.strip() or f"{old_core}（已确认转向：{branch_topic or p.current_branch}）"
            self.ledger.goal.core_purpose = updated
            self.ledger.goal.status = "locked"
            self.ledger.goal.change_log.append(
                GoalChangeEntry(turn=turn, action="user_confirmed_pivot", from_value=old_core, to_value=updated)
            )
            p.snooze_until_turn = None
            p.consecutive_legit_deep_turns = 0
            p.core_stalled_turns = 0
            p.consecutive_drift_turns = 0
            p.current_branch = None
            p.branch_turns = 0
            p.last_alert_turn = None
            p.last_yellow_hint_turn = None
            p.window_reset_turn = turn
            p.status_light = "green"
            return None

        if action_id == "snooze_3":
            p.consecutive_drift_turns = 0
            p.snooze_until_turn = turn + 3
            p.window_reset_turn = turn
            p.status_light = "blue"
            return None

        if action_id == "regenerate_hold_stance":
            self.pending_anchor_prompt = build_anchor_reinjection_prompt(
                self.ledger, "regenerate_hold_stance", extra_note=branch_topic
            )
            return self.pending_anchor_prompt

        if action_id == "accept_new_stance":
            for s in self.ledger.stances:
                if branch_topic and (branch_topic in s.topic or s.topic in branch_topic):
                    s.user_decision = new_core_purpose.strip() or s.user_decision or "用户接受新方向"
                    s.status = "active"
            return None

        return None

    def consume_pending_anchor(self) -> str | None:
        prompt = self.pending_anchor_prompt
        self.pending_anchor_prompt = None
        return prompt

    def pivot_count(self) -> int:
        return sum(1 for c in self.ledger.goal.change_log if c.action == "user_confirmed_pivot")

    def to_state_dict(self) -> dict[str, Any]:
        return {
            "generation": self.generation,
            "decision_version": self.decision_version,
            "memory_log": self.memory_log,
            "memory_rejections": self.memory_rejections,
            "drift_notified": self.drift_notified,
            "last_correction": self.last_correction,
            "ledger": self.ledger.model_dump(),
            "history": self.history,
            "intervention": self.intervention.model_dump(),
            "last_question": self.last_question,
            "pending_anchor_prompt": self.pending_anchor_prompt,
            "drift_threshold": self.drift_threshold,
            "vague_pref_threshold": self.vague_pref_threshold,
            "legit_deep_checkin": self.legit_deep_checkin,
        }

    @classmethod
    def from_state_dict(cls, data: dict[str, Any], judge_client: LLMClient) -> "DriftGuardEngine":
        eng = cls(
            judge_client=judge_client,
            drift_threshold=int(data.get("drift_threshold", 3)),
            vague_pref_threshold=int(data.get("vague_pref_threshold", 2)),
            legit_deep_checkin=int(data.get("legit_deep_checkin", 5)),
        )
        eng.generation = data.get("generation", "legacy")
        eng.memory_rejections = list(data.get("memory_rejections", []))[-64:]
        eng.memory_log = list(data.get("memory_log", []))
        eng.decision_version = data.get("decision_version", 0)
        eng.drift_notified = data.get("drift_notified", False)
        eng.last_correction = data.get("last_correction", "")
        eng.ledger = ExternalLedger.model_validate(data["ledger"])
        eng.history = list(data.get("history", []))
        eng.last_question = tuple(data.get("last_question") or ())
        eng.intervention = Intervention.model_validate(data.get("intervention") or {})
        # Retire queued proactive anchors from older installations.
        anchor = data.get("pending_anchor_prompt") or ""
        eng.pending_anchor_prompt = anchor if "请复核上一轮的判断变化" in anchor else None
        return eng
