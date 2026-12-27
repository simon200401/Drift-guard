"""Turn audit events into one bounded intervention, without making another model call."""

from typing import Optional

from .schemas import ExternalLedger, GuardianAlert, Intervention, JudgeOutput, MemoryDelta


def choose_intervention(
    turn: int, ledger: ExternalLedger, judge: JudgeOutput, alerts: list[GuardianAlert],
    risk: Optional[MemoryDelta] = None, *, continued_side: bool = False,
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

    # Real-time semantic signals are independent of the progress light and branch.
    wire = judge.realtime
    if wire is not None:
        evidence = wire.evidence.strip()
        if judge.goal_conflict and evidence:
            return plan("L3", "仅当仍有未授权且当前必须解决的取舍时，说明冲突并只问必要的一件事。继续不受影响的部分。",
                        f"当前约束无法兼顾。{evidence}")
        if correction:
            return plan("L2", "简短更正会影响决定的错误，保留用户的执行选择。", evidence)
        if risk:
            return plan("L2", "只说明变化及新增影响，继续执行已授权部分。", f"{risk.topic}：{risk.basis}，{risk.value}。")
        if (goal.status != "locked" or not goal.core_purpose or not evidence
                or wire.stance_issue or wire.conflict or any(d.kind == "risk_change" for d in wire.updates)
                or (progress.snooze_until_turn is not None and turn <= progress.snooze_until_turn)):
            return Intervention()
        if continued_side and judge.turn_type == "planned_side":
            return plan("L1", "照常回答用户当前问题，不主动追加无关任务或邀请继续扩展。不提醒、不劝返。")
        if judge.turn_type != "drift_or_spin":
            return Intervention()
        if "drift_or_spin" in kinds:
            return plan("L2", "自然说明一次具体影响，继续回答用户的问题，尊重其探索选择，不要求确认。",
                        f"原定目标「{goal.core_purpose}」。{evidence}")
        if "drift_yellow_hint" in kinds:
            return plan("L1", f"完整回答当前问题，停止自行追加无关延伸，不提醒或追问。影响依据：{evidence}")
        return Intervention()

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
        if drift:
            return plan("L2", "如果仍然偏离，只提醒一次，不索要确认。",
                        f"「{branch}」可以先留着，建议接下来先推进「{core}」。")
        if "drift_yellow_hint" in kinds:
            return plan("L1", f"核心目标是「{core}」。复用已有结论，自然收敛，不追问。")

    return plan("L1", "") if correction else Intervention()
