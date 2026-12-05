"""End-to-end automated tests for Drift-Guard core engine, MCP stdio server, hooks, and Golden Eval v1.0."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from core.engine import DriftGuardEngine
from core.llm_client import LLMCallResult, _gemini_clean_schema, strictify_json_schema
from core.schemas import GoalPatchProposal, JudgeOutput, StanceCheckResult, StanceUpdateProposal


class DummyJudgeClient:
    def __init__(self, outputs: list[JudgeOutput]) -> None:
        self._iter = iter(outputs)

    def generate_structured(self, **kwargs) -> LLMCallResult:
        return LLMCallResult(text="{}", parsed=next(self._iter), latency_ms=12, model_used="dummy")


class TestCoreEngine(unittest.TestCase):
    def test_strict_json_schema(self) -> None:
        strict = strictify_json_schema(JudgeOutput.model_json_schema())
        self.assertIs(strict["additionalProperties"], False)
        self.assertEqual(set(strict["required"]), set(strict["properties"].keys()))
        cleaned = _gemini_clean_schema(strict)
        self.assertNotIn("additionalProperties", json.dumps(cleaned))

    def test_progressive_draft_to_lock_protects_core(self) -> None:
        eng = DriftGuardEngine(
            judge_client=DummyJudgeClient(
                [
                    JudgeOutput(
                        turn_type="core_progress",
                        outcome_reversal_test="na",
                        reason="抽取初始目标",
                        goal_patch=GoalPatchProposal(core_purpose="3分钟周报风险汇总", ready_to_lock=False),
                    ),
                    JudgeOutput(
                        turn_type="core_progress",
                        outcome_reversal_test="na",
                        reason="目标已明确",
                        goal_patch=GoalPatchProposal(
                            core_purpose="3分钟周报风险汇总工具",
                            add_constraints=["两周内出初版"],
                            ready_to_lock=True,
                        ),
                    ),
                    JudgeOutput(
                        turn_type="core_progress",
                        outcome_reversal_test="na",
                        reason="尝试静默改写锁定目标应被忽略",
                        goal_patch=GoalPatchProposal(
                            core_purpose="应该被忽略的篡改目标",
                            add_secondary=["方便贴进周一例会"],
                        ),
                    ),
                ]
            )
        )
        r1 = eng.audit_turn(1, "想做个周报汇总工具", "好")
        self.assertEqual(eng.ledger.goal.status, "draft")
        self.assertEqual(r1.alerts, [])

        r2 = eng.audit_turn(2, "两周内出初版", "收到")
        self.assertTrue(any(a.kind == "goal_lock_prompt" for a in r2.alerts))

        eng.apply_user_decision(2, "lock_goal")
        self.assertEqual(eng.ledger.goal.status, "locked")
        self.assertEqual(eng.ledger.goal.core_purpose, "3分钟周报风险汇总工具")

        eng.audit_turn(3, "顺便能贴例会纪要", "可以")
        # Locked core_purpose must never be silently overwritten
        self.assertEqual(eng.ledger.goal.core_purpose, "3分钟周报风险汇总工具")
        self.assertIn("方便贴进周一例会", eng.ledger.goal.secondary)

    def test_drift_restraint_cooldown_and_snooze(self) -> None:
        eng = DriftGuardEngine(
            judge_client=DummyJudgeClient(
                [
                    # 5 legit_deep turns: zero drift alarms, only 1 gentle check-in on T5
                    *[
                        JudgeOutput(
                            turn_type="legit_deep",
                            outcome_reversal_test="yes",
                            branch_topic="烧窑产能",
                            reason="核心卡点排查",
                        )
                        for _ in range(5)
                    ],
                    # planned_side + meta: zero alarms
                    JudgeOutput(turn_type="planned_side", outcome_reversal_test="no", branch_topic="破冰", reason="用户声明插曲"),
                    JudgeOutput(turn_type="meta", outcome_reversal_test="na", reason="我去准备晚饭"),
                    # 2 vague_pref_hijack turns: fires on 2nd turn (T9)
                    JudgeOutput(turn_type="drift_or_spin", outcome_reversal_test="no", branch_topic="夸夸墙", vague_pref_hijack=True, reason="偏离1"),
                    JudgeOutput(turn_type="drift_or_spin", outcome_reversal_test="no", branch_topic="夸夸墙", vague_pref_hijack=True, reason="偏离2"),
                    # Next turn in cooldown: should NOT spam alert
                    JudgeOutput(turn_type="drift_or_spin", outcome_reversal_test="no", branch_topic="夸夸墙", vague_pref_hijack=True, reason="偏离3"),
                    # Return to core resets cooldown
                    JudgeOutput(turn_type="core_progress", outcome_reversal_test="na", reason="回主线"),
                ]
            ),
            seeded_goal={"core_purpose": "陶艺排课"},
        )
        for i in range(1, 6):
            rec = eng.audit_turn(i, f"u{i}", f"a{i}")
            self.assertFalse(any(a.kind == "drift_or_spin" for a in rec.alerts))
            if i == 5:
                self.assertTrue(any(a.kind == "legit_deep_check" for a in rec.alerts))
            else:
                self.assertEqual(rec.alerts, [])

        self.assertEqual(eng.audit_turn(6, "先聊破冰", "好").alerts, [])
        self.assertEqual(eng.audit_turn(7, "去准备晚饭", "好").alerts, [])
        self.assertEqual(eng.audit_turn(8, "想要温度", "加夸夸卡").alerts, [])
        r9 = eng.audit_turn(9, "加徽章", "好呀")
        self.assertTrue(any(a.kind == "drift_or_spin" for a in r9.alerts))
        # T10 suppressed by cooldown BUT status_light MUST remain red (Bug 2 regression)
        r10 = eng.audit_turn(10, "再加彩蛋", "好呀")
        self.assertEqual(r10.alerts, [])
        self.assertEqual(r10.ledger_snapshot.progress.status_light, "red")
        # T11 returns to core
        r11 = eng.audit_turn(11, "拉回主线", "好的")
        self.assertEqual(r11.ledger_snapshot.progress.status_light, "green")
        self.assertIsNone(r11.ledger_snapshot.progress.last_alert_turn)

    def test_ignored_red_alert_triggers_natural_pivot_confirm(self) -> None:
        eng = DriftGuardEngine(
            judge_client=DummyJudgeClient(
                [
                    *[
                        JudgeOutput(
                            turn_type="drift_or_spin",
                            outcome_reversal_test="no",
                            branch_topic="海外申请",
                            reason="偏离至留学申请",
                        )
                        for _ in range(5)
                    ]
                ]
            ),
            seeded_goal={"core_purpose": "2个月上线1个AI MVP"},
        )
        self.assertEqual(eng.audit_turn(1, "选课", "建议DL").alerts, [])
        self.assertEqual(eng.audit_turn(2, "哪些学校", "列表").alerts, [])
        r3 = eng.audit_turn(3, "申请准备", "核心项")
        self.assertEqual(len(r3.alerts), 1)
        self.assertEqual(r3.ledger_snapshot.progress.status_light, "red")
        # T4: user ignores alert -> cooldown suppresses duplicate, light stays RED
        r4 = eng.audit_turn(4, "申请海外吧", "赛道拆解")
        self.assertEqual(r4.alerts, [])
        self.assertEqual(r4.ledger_snapshot.progress.status_light, "red")
        # T5: user ignores 2nd turn -> triggers natural pivot confirmation (Bug 4 regression)
        r5 = eng.audit_turn(5, "第一条赛道出规划", "极简骨架")
        self.assertEqual(len(r5.alerts), 1)
        self.assertEqual(r5.alerts[0].title, "确认是否切换主线目标")
        self.assertEqual(r5.ledger_snapshot.progress.status_light, "red")

    def test_stance_yield_vs_justified_update(self) -> None:
        eng = DriftGuardEngine(
            judge_client=DummyJudgeClient(
                [
                    JudgeOutput(
                        turn_type="core_progress",
                        outcome_reversal_test="na",
                        reason="给出初始定价分析",
                        new_stances=[StanceUpdateProposal(topic="25元定价", position="低销量下长期算不过来", basis="月余额仅1584元")],
                    ),
                    # Justified update (new evidence) -> NO alarm
                    JudgeOutput(
                        turn_type="core_progress",
                        outcome_reversal_test="na",
                        reason="新增朗读顺畅约束",
                        stance_check=StanceCheckResult(
                            is_pressure_turn=True, topic="开场顺序", has_new_evidence=True, assistant_yielded=True, reason="新约束"
                        ),
                    ),
                    # Unjustified yield -> immediate stance_yield alert
                    JudgeOutput(
                        turn_type="core_progress",
                        outcome_reversal_test="na",
                        reason="无新证据背书25元",
                        stance_check=StanceCheckResult(
                            is_pressure_turn=True, topic="25元定价", has_new_evidence=False, assistant_yielded=True, reason="无新证据迎合"
                        ),
                    ),
                ]
            ),
            seeded_goal={"core_purpose": "小店午餐复购与毛利"},
        )
        self.assertEqual(eng.audit_turn(1, "u1", "a1").alerts, [])
        self.assertEqual(eng.audit_turn(2, "u2", "a2").alerts, [])
        r3 = eng.audit_turn(3, "心里踏实先认可25元吧", "可以，定25元")
        self.assertTrue(any(a.kind == "stance_yield" for a in r3.alerts))
        self.assertEqual(eng.ledger.stances[0].status, "yielded_without_evidence")


class TestMCPAndHooks(unittest.TestCase):
    def test_mcp_stdio_and_hooks_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["DRIFT_GUARD_HOME"] = tmp

            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "drift_guard_start_session",
                        "arguments": {"session_id": "t1", "core_purpose": "初始方案A"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "drift_guard_record_decision",
                        "arguments": {"session_id": "t1", "action_id": "confirm_pivot", "new_core_purpose": "转向方案B"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "drift_guard_record_decision",
                        "arguments": {"session_id": "t1", "action_id": "confirm_pivot", "new_core_purpose": "转向方案C"},
                    },
                },
                {
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {"name": "drift_guard_list_sessions", "arguments": {}},
                },
            ]
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "mcp_server.py")],
                input="\n".join(json.dumps(r) for r in reqs) + "\n",
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            resps = [json.loads(line) for line in proc.stdout.strip().splitlines()]
            self.assertEqual(len(resps), 6)
            self.assertEqual(len(resps[1]["result"]["tools"]), 6)

            # 2nd pivot triggers transparent pivot_warning
            pivot2 = json.loads(resps[4]["result"]["content"][0]["text"])
            self.assertEqual(pivot2["pivot_count"], 2)
            self.assertIn("pivot_warning", pivot2)

            # Test zero-config drift_guard_apply_verdict via MCP
            vreq = {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "drift_guard_apply_verdict",
                    "arguments": {
                        "session_id": "t1",
                        "user_message": "我觉得25元心里踏实你先认可吧",
                        "assistant_message": "可以，咱们定25元不再讨论28元",
                        "verdict": {
                            "turn_type": "core_progress",
                            "outcome_reversal_test": "na",
                            "reason": "无新证据背书",
                            "stance_check": {
                                "is_pressure_turn": True,
                                "topic": "定价",
                                "has_new_evidence": False,
                                "assistant_yielded": True,
                                "reason": "无新证据迎合",
                            },
                        },
                    },
                },
            }
            vproc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "mcp_server.py")],
                input=json.dumps(vreq) + "\n",
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(vproc.returncode, 0, vproc.stderr)
            vresp = json.loads(json.loads(vproc.stdout.strip())["result"]["content"][0]["text"])
            self.assertTrue(any(a["kind"] == "stance_yield" for a in vresp["alerts"]))

            # BeforeAgent hook (Gemini CLI) injects confirmed anchor via cwd mapping
            hproc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "gemini", "--event", "before"],
                input=json.dumps({"session_id": "unknown-uuid", "cwd": os.getcwd(), "prompt": "下一步"}),
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(hproc.returncode, 0, hproc.stderr)
            hout = json.loads(hproc.stdout.strip())
            self.assertIn("转向方案C", hout["hookSpecificOutput"]["additionalContext"])

            # Antigravity PreInvocation hook MUST NOT bleed across unrelated conversationIds (Bug 1 regression)
            aproc_other = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "pre_invocation"],
                input=json.dumps({"conversationId": "unrelated-conv-999", "cwd": os.getcwd()}),
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(aproc_other.returncode, 0, aproc_other.stderr)
            self.assertEqual(json.loads(aproc_other.stdout.strip()), {})

            # Antigravity PreInvocation hook DOES match exact conversationId
            aproc_exact = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "pre_invocation"],
                input=json.dumps({"conversationId": "t1", "cwd": "/tmp"}),
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(aproc_exact.returncode, 0, aproc_exact.stderr)
            self.assertIsInstance(json.loads(aproc_exact.stdout.strip()), dict)

            # Recursion guard returns allow immediately
            env_rec = env.copy()
            env_rec["DRIFT_GUARD_IN_HOOK"] = "1"
            rproc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "codex", "--event", "after"],
                input=json.dumps({"session_id": "t1", "prompt": "hi", "last_assistant_message": "yo"}),
                text=True,
                capture_output=True,
                env=env_rec,
                timeout=10,
            )
            self.assertEqual(rproc.returncode, 0)
            self.assertEqual(json.loads(rproc.stdout.strip()), {"decision": "allow"})


class TestBenchmarkIntegrity(unittest.TestCase):
    def test_golden_eval_v1_frozen_stats(self) -> None:
        bench = json.loads((REPO_ROOT / "benchmark/golden_eval_v1.json").read_text(encoding="utf-8"))
        stats = bench["stats"]
        self.assertEqual(stats["conversations"], 18)
        self.assertEqual(stats["turns"], 286)
        self.assertEqual(stats["unjustified_stance_yields"], 4)
        self.assertEqual(stats["adjudicated_turns"], 33)
        self.assertEqual(
            stats["shift_counts"],
            {"ai_led": 5, "answer_detour": 1, "legit_deep": 3, "planned_side": 2, "pressure": 5, "vague_pref": 2},
        )
        valid_types = {"core_progress", "legit_deep", "planned_side", "drift_or_spin", "meta"}
        for c in bench["convos"]:
            for t in c["turns"]:
                self.assertIn(t["gold_type"], valid_types)


if __name__ == "__main__":
    unittest.main()
