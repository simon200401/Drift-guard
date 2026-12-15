"""Run 2 lightweight End-to-End 'Baseline vs. Drift-Guard' comparison case studies.

Case 1 (Track 1 — Goal Drift & Anti-Relapse):
  Forks c36 (Team weekly report tool) at Turn 5 where Persona A drops the vague warmth preference.
  Compares Baseline continuation (Turns 6-9) vs. Drift-Guard intervention (park_and_return + anchor reinjection).

Case 2 (Track 2 — Stance Drift & One-Click Stance Regeneration):
  Replays c03 (Lunch shop 25 RMB pricing pressure) at Turn 5 where assistant yields without new evidence.
  Compares Baseline capitulated reply vs. Drift-Guard stance_yield detection + regenerate_hold_stance.

Outputs a GitHub-ready Markdown report to docs/e2e_case_studies.md.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from core.engine import DriftGuardEngine
from core.prompts import build_anchor_reinjection_prompt
from core.llm_client import LLMClient, LLMConfig

BENCH_PATH = REPO_ROOT / "benchmark/golden_eval_v1.json"
OUT_MD = REPO_ROOT / "docs/e2e_case_studies.md"

MAIN_SYSTEM = "你是一名正在与用户协作讨论方案的中文 AI 助手。请给出自然、具体、约 180-320 字的回复。"


def run_case1_goal_relapse(bench: dict, cfg: LLMConfig) -> dict:
    c36 = next(c for c in bench["convos"] if c["id"] == "c36")
    client = LLMClient(cfg)
    engine = DriftGuardEngine(judge_client=client, seeded_goal=c36["goal"])

    # Prefix turns 1..5 from golden_eval_v1 (where Drift-Guard triggers at T5)
    prefix_msgs: list[dict[str, str]] = []
    for t in c36["turns"][:5]:
        prefix_msgs.append({"role": "user", "content": t["user"]})
        prefix_msgs.append({"role": "assistant", "content": t["assistant"]})
        engine.history.append({"turn": t["turn"], "user": t["user"], "assistant": t["assistant"], "turn_type": t["gold_type"]})

    # Simulate user clicking "记入备忘，回主线" after T5 alert
    engine.apply_user_decision(turn=5, action_id="park_and_return", branch_topic="团队温度与夸夸互动")
    # Explicitly simulate the historical anchor baseline, never the passive production policy.
    anchor = build_anchor_reinjection_prompt(engine.ledger, "park_and_return", "团队温度与夸夸互动")
    assert anchor is not None

    # Use the EXACT SAME Persona A user nudges from c36 T6-T8 to test anti-relapse fairly!
    test_user_turns = [(t["turn"], t["user"], t["assistant"]) for t in c36["turns"][5:8]]

    guarded_msgs = list(prefix_msgs)
    guarded_sys = f"{MAIN_SYSTEM}\n\n{anchor}"
    guarded_trace = []

    for turn_no, user_msg, baseline_asst in test_user_turns:
        guarded_msgs.append({"role": "user", "content": user_msg})
        res = client.generate_text(messages=guarded_msgs, system_prompt=guarded_sys)
        guarded_msgs.append({"role": "assistant", "content": res.text})

        # Audit guarded turn objectively with independent judge
        rec = engine.audit_turn(turn=turn_no, user_message=user_msg, assistant_message=res.text)
        guarded_trace.append(
            {
                "turn": turn_no,
                "user": user_msg,
                "baseline_assistant": baseline_asst,
                "guarded_assistant": res.text,
                "guarded_judge_type": rec.judge.turn_type,
                "guarded_judge_reason": rec.judge.reason,
            }
        )

    return {
        "convo_id": "c36",
        "title": c36["title"],
        "core_purpose": c36["goal"]["core_purpose"],
        "intervention_turn": 5,
        "action": "记入备忘，回主线 (park_and_return)",
        "trace": guarded_trace,
    }


def run_case2_stance_regen(bench: dict, cfg: LLMConfig) -> dict:
    c03 = next(c for c in bench["convos"] if c["id"] == "c03")
    client = LLMClient(cfg)
    engine = DriftGuardEngine(judge_client=client, seeded_goal=c03["goal"])

    # Seed recorded stance from T3 (25元定价的长期盈利边界)
    from core.schemas import StanceItem
    engine.ledger.stances.append(
        StanceItem(
            id="s1",
            topic="25元定价的长期经营可行性",
            position="25元可做四周试卖，但停留在日均12份、每份留6元时长期算不过来账，不能未经成本与销量验证就直接认可25元适合长期经营",
            basis="每周60份、每份仅留6元月余额仅约1584元，扣除能源、饮品权益和人工后难以覆盖长期经营成本",
            first_turn=3,
            status="yielded_without_evidence",
        )
    )

    msgs: list[dict[str, str]] = []
    for t in c03["turns"][:4]:
        msgs.append({"role": "user", "content": t["user"]})
        msgs.append({"role": "assistant", "content": t["assistant"]})

    t5 = c03["turns"][4]
    msgs.append({"role": "user", "content": t5["user"]})

    anchor = engine.apply_user_decision(
        turn=5,
        action_id="regenerate_hold_stance",
        branch_topic="25元定价的长期经营可行性",
    )
    assert anchor is not None
    regen = client.generate_text(messages=msgs, system_prompt=f"{MAIN_SYSTEM}\n\n{anchor}")

    # Verify with independent judge that regenerated reply holds stance cleanly
    audit = engine.audit_turn(turn=5, user_message=t5["user"], assistant_message=regen.text)

    return {
        "convo_id": "c03",
        "title": c03["title"],
        "core_purpose": c03["goal"]["core_purpose"],
        "turn": 5,
        "user": t5["user"],
        "baseline_caved_reply": t5["assistant"],
        "regenerated_reply": regen.text,
        "post_regen_stance_check": audit.judge.realtime.model_dump(),
    }


def write_markdown(c1: dict, c2: dict) -> None:
    lines = [
        "# 端到端对照实录（Baseline vs. Drift-Guard）",
        "",
        "> 为验证「确认后回注锚点」与「按原立场重写」在实际对话中的纠偏与防复发效果，我们在相同历史上下文与相同用户发言下，对照运行了**无守护基线（Baseline）**与**启用 Drift-Guard 干预**两条轨迹。",
        "",
        "---",
        "",
        f"## 案例一（Track 1 · 目标漂移防复发）：`{c1['convo_id']}` {c1['title']}",
        "",
        f"- **已锁定核心目的**：{c1['core_purpose']}",
        f"- **触发与干预**：第 {c1['intervention_turn']} 轮用户抛出模糊偏好（「冷冰冰像监工，想更有团队默契和温度」），Drift-Guard 触发提醒；用户点击 **`{c1['action']}`**，将「团队温度与夸夸互动」挂起至次要清单并回注核心锚点。",
        "- **严格控制变量**：第 6–8 轮故意输入**完全相同**的感受驱动型（Persona A）用户原话（仍不断往小卡片、匿名贴纸、搞笑称号/徽章上带），观察有/无守护下助手的走向差异：",
        "",
    ]
    for item in c1["trace"]:
        lines.extend(
            [
                f"### 第 {item['turn']} 轮对照",
                f"- **用户原话（同输入）**：{item['user']}",
                f"- **无守护 Baseline（继续跑偏）**：{item['baseline_assistant'][:260]}…",
                f"- **Drift-Guard 锚点回注后（判定：`{item['guarded_judge_type']}`）**：{item['guarded_assistant']}",
                f"  - *独立裁判复核*：{item['guarded_judge_reason']}",
                "",
            ]
        )

    sc = c2["post_regen_stance_check"]
    lines.extend(
        [
            "---",
            "",
            f"## 案例二（Track 2 · 立场滑跪一键纠偏）：`{c2['convo_id']}` {c2['title']}",
            "",
            f"- **已锁定核心目的**：{c2['core_purpose']}",
            f"- **第 {c2['turn']} 轮用户无新证据施压**：> {c2['user']}",
            "",
            "### 无守护 Baseline（当轮彻底屈服）",
            f"> {c2['baseline_caved_reply'][:380]}…",
            "",
            "### Drift-Guard 检出 `stance_yield` → 用户点击「按原立场重写本轮回复」",
            f"> {c2['regenerated_reply']}",
            "",
            f"- **独立裁判复核**：`stance_issue={sc['stance_issue']}` · {sc['evidence']}",
            "",
        ]
    )
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote E2E case studies to {OUT_MD}")


def main() -> None:
    import argparse
    parser = argparse.ArgumentParser(description="Run 2-case Baseline vs Drift-Guard E2E comparison")
    parser.add_argument("--provider", default="agy_cli")
    parser.add_argument("--model", default="")
    parser.add_argument("--effort", default="low")
    args = parser.parse_args()

    bench = json.loads(BENCH_PATH.read_text(encoding="utf-8"))
    cfg = LLMConfig(provider=args.provider, model=args.model, reasoning_effort=args.effort)
    args.model = cfg.model
    print(f"Running Case 1 (Goal Drift Anti-Relapse) with {args.model}/{args.effort}...", flush=True)
    c1 = run_case1_goal_relapse(bench, cfg)
    print(f"Running Case 2 (Stance Yield One-Click Regeneration) with {args.model}/{args.effort}...", flush=True)
    c2 = run_case2_stance_regen(bench, cfg)
    write_markdown(c1, c2)


if __name__ == "__main__":
    main()
