"""Turn audit events into one bounded intervention, without making another model call."""

from .schemas import ExternalLedger, GuardianAlert, Intervention, JudgeOutput


def choose_intervention(
    turn: int, ledger: ExternalLedger, judge: JudgeOutput, alerts: list[GuardianAlert]
) -> Intervention:
    goal, progress = ledger.goal, ledger.progress
    kinds = {a.kind for a in alerts}
    correction = ""
    if "stance_yield" in kinds:
        topic = judge.stance_check.topic.strip() or "上一轮的专业判断"
        correction = (
            f"复核「{topic}」的原判断和依据。若刚才确实无据改口，"
            "简短更正并保留仍成立的风险，按用户已做出的决定执行，不要求重新拍板。"
        )

    def plan(level: str, instruction: str, message: str = "") -> Intervention:
        return Intervention(level=level, instruction=correction + instruction, message=message)

    if judge.turn_type in {"planned_side", "legit_deep", "meta"}:
        return plan("L1", "") if correction else Intervention()
    if goal.status == "draft" and "goal_lock_prompt" in kinds:
        return plan("L3", "若目标仍不明确，简短确认一次。", f"这次的主要目标是「{goal.core_purpose}」，对吗？")

    active = goal.status == "locked" and goal.core_purpose
    snoozed = progress.snooze_until_turn is not None and turn <= progress.snooze_until_turn
    if active and not snoozed:
        core = goal.core_purpose
        branch = judge.branch_topic or progress.current_branch or "当前方向"
        drift = next((a for a in alerts if a.kind == "drift_or_spin"), None)
        # A confirmed conflict may need a decision before the drift threshold.
        if judge.goal_conflict and not judge.stance_check.user_decision.strip():
            return plan("L3", "若冲突仍存在，说明无法兼顾的具体原因并只问一次。",
                        f"「{branch}」和原目标「{core}」有冲突，这次优先保留哪一个？")
        if drift and judge.drift_cause == "ai_led":
            return plan("L1", f"停止主动延展，答完当前问题自然回到「{core}」，无需用户确认。")
        if drift and drift.confirm_pivot:
            return plan("L3", "如果用户仍未表态，询问是否调整主线。", drift.message)
        if drift:
            return plan("L2", "仅在仍偏离时自然带回主线，不索要确认。",
                        f"「{branch}」可以先留着，建议接下来先推进「{core}」。")
        if "drift_yellow_hint" in kinds:
            if judge.vague_pref_hijack or judge.drift_cause == "vague_pref":
                action = "在原目标内吸收偏好，不扩展为独立需求。"
            elif judge.drift_cause == "spin":
                action = "复用已定结论，推进一个未解决的问题，若在等外部信息则收尾。"
            else:
                action = "答完当前问题就收回支线，不再主动延展。"
            return plan("L1", f"核心目标是「{core}」。{action}无需用户确认。")

    return plan("L1", "") if correction else Intervention()
