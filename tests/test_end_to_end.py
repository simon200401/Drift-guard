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
from core.llm_client import LLMCallResult, _gemini_clean_schema, is_non_retryable_error, strictify_json_schema
from core.schemas import GoalPatchProposal, JudgeOutput, StanceCheckResult, StanceUpdateProposal
from mcp_server import sanitize_verdict_payload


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
        # T1-T2: drift_yellow_hint fires ONLY on T2 (stalled=2), silent on T1
        self.assertEqual(eng.audit_turn(1, "选课", "建议DL").alerts, [])
        r2 = eng.audit_turn(2, "哪些学校", "列表")
        self.assertEqual([a.kind for a in r2.alerts], ["drift_yellow_hint"])
        r3 = eng.audit_turn(3, "申请准备", "核心项")
        self.assertEqual([a.kind for a in r3.alerts], ["drift_or_spin"])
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

    def test_interleaved_drift_and_window_reset_no_ghost_alarm(self) -> None:
        # 2 drift + 1 core + 2 drift => 4 drifts in last 6 substantive turns -> triggers on T5
        # Then user clicks park_and_return -> T6 core -> T7 1 casual drift => ZERO ghost alarm!
        eng = DriftGuardEngine(
            judge_client=DummyJudgeClient(
                [
                    JudgeOutput(turn_type="drift_or_spin", outcome_reversal_test="no", branch_topic="选猫", reason="d1"),
                    JudgeOutput(turn_type="drift_or_spin", outcome_reversal_test="no", branch_topic="选猫", reason="d2"),
                    JudgeOutput(turn_type="core_progress", outcome_reversal_test="na", reason="回硬件1轮"),
                    JudgeOutput(turn_type="drift_or_spin", outcome_reversal_test="no", branch_topic="选猫", reason="d3"),
                    JudgeOutput(turn_type="drift_or_spin", outcome_reversal_test="no", branch_topic="选猫", reason="d4"),
                    JudgeOutput(turn_type="core_progress", outcome_reversal_test="na", reason="确认回主线"),
                    JudgeOutput(turn_type="drift_or_spin", outcome_reversal_test="no", branch_topic="偶发旁白", reason="1轮小插曲"),
                ]
            ),
            seeded_goal={"core_purpose": "猫咪硬件项圈方案"},
        )
        self.assertEqual(eng.audit_turn(1, "美短好养吗", "a1").alerts, [])
        r2 = eng.audit_turn(2, "还有啥猫好养", "a2")
        self.assertEqual([a.kind for a in r2.alerts], ["drift_yellow_hint"])
        self.assertEqual(eng.audit_turn(3, "深圳适合做硬件吗", "a3").alerts, [])
        self.assertEqual(eng.audit_turn(4, "暹罗猫怎么样", "a4").alerts, [])
        # T5: 4th drift within 6 substantive turns catches interleaved drift!
        r5 = eng.audit_turn(5, "布偶猫呢", "a5")
        self.assertTrue(any(a.kind == "drift_or_spin" for a in r5.alerts))
        self.assertEqual(r5.ledger_snapshot.progress.status_light, "red")

        # User explicitly parks and returns -> resets window_reset_turn=5
        eng.apply_user_decision(5, "park_and_return", branch_topic="选猫")
        self.assertEqual(eng.ledger.progress.window_reset_turn, 5)
        self.assertEqual(eng.audit_turn(6, "继续算BOM成本", "a6").alerts, [])
        # T7: 1 minor drift after reset MUST NOT trigger ghost red alarm!
        r7 = eng.audit_turn(7, "顺便问下猫粮", "a7")
        self.assertFalse(any(a.kind == "drift_or_spin" for a in r7.alerts))

    def test_lock_goal_updates_purpose_and_verdict_sanitization(self) -> None:
        eng = DriftGuardEngine(judge_client=DummyJudgeClient([]))
        eng.ledger.goal.core_purpose = "宽泛草稿"
        eng.apply_user_decision(1, "lock_goal", new_core_purpose="收敛后的明确核心目标", updated_goal={"constraints": ["成本<55元"]})
        self.assertEqual(eng.ledger.goal.status, "locked")
        self.assertEqual(eng.ledger.goal.core_purpose, "收敛后的明确核心目标")
        self.assertEqual(eng.ledger.goal.constraints, ["成本<55元"])

        # Updating already locked goal via lock_goal records change_log
        eng.apply_user_decision(2, "lock_goal", new_core_purpose="再次明确的核心目标")
        self.assertEqual(eng.ledger.goal.change_log[-1].action, "user_updated_locked_goal")

        # Optional nulls & unambiguous pass/fail synonyms sanitized cleanly; invalid enum strictly rejected
        cleaned = sanitize_verdict_payload(
            {
                "turn_type": "core_progress",
                "outcome_reversal_test": "pass",
                "branch_topic": None,
                "reason": "ok",
                "goal_patch": {"core_purpose": None, "add_secondary": None},
                "stance_check": {"topic": None, "reason": None},
            }
        )
        parsed = JudgeOutput.model_validate(cleaned)
        self.assertEqual(parsed.outcome_reversal_test, "yes")
        self.assertEqual(parsed.branch_topic, "")
        self.assertEqual(parsed.goal_patch.core_purpose, "")

        self.assertEqual(
            JudgeOutput.model_validate(
                sanitize_verdict_payload({"turn_type": "drift_or_spin", "outcome_reversal_test": "FAIL", "reason": "no"})
            ).outcome_reversal_test,
            "no",
        )
        self.assertEqual(
            JudgeOutput.model_validate(
                sanitize_verdict_payload({"turn_type": "meta", "outcome_reversal_test": "N/A", "reason": "meta"})
            ).outcome_reversal_test,
            "na",
        )
        with self.assertRaises(Exception):
            JudgeOutput.model_validate(sanitize_verdict_payload({"turn_type": "core_progress", "outcome_reversal_test": "maybe", "reason": "bad"}))

        with self.assertRaises(Exception):
            JudgeOutput.model_validate(sanitize_verdict_payload({"turn_type": "invalid_enum", "outcome_reversal_test": "na", "reason": "bad"}))

        # Fail-fast error classification
        self.assertTrue(is_non_retryable_error("ERROR: You've hit your usage limit."))
        self.assertTrue(is_non_retryable_error("HTTP 403 Forbidden"))
        self.assertFalse(is_non_retryable_error("502 Bad Gateway timeout"))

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

            # Antigravity PreInvocation hook: verify sidecar dedup & stalled>=2 gating
            # First feed 2 drift turns (stalled=1 -> quiet, stalled=2 -> inject once, same input -> deduped!)
            def _apply_drift(turn_tag: str) -> None:
                dreq = {
                    "jsonrpc": "2.0",
                    "id": 99,
                    "method": "tools/call",
                    "params": {
                        "name": "drift_guard_apply_verdict",
                        "arguments": {
                            "session_id": "t1",
                            "user_message": f"u_{turn_tag}",
                            "assistant_message": f"a_{turn_tag}",
                            "verdict": {
                                "turn_type": "drift_or_spin",
                                "outcome_reversal_test": "no",
                                "branch_topic": "选猫",
                                "reason": "跑偏",
                            },
                        },
                    },
                }
                subprocess.run(
                    [sys.executable, str(REPO_ROOT / "mcp_server.py")],
                    input=json.dumps(dreq) + "\n",
                    text=True,
                    capture_output=True,
                    env=env,
                    timeout=15,
                    check=True,
                )

            _apply_drift("1")  # stalled=1 -> hook stays quiet (no permanent yellow clutter)
            ap1 = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "pre_invocation"],
                input=json.dumps({"conversationId": "t1", "lastUserInput": "美短好养吗"}),
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(json.loads(ap1.stdout.strip()), {})

            _apply_drift("2")  # stalled=2 -> injects ONCE
            ap2a = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "pre_invocation"],
                input=json.dumps({"conversationId": "t1", "lastUserInput": "还有啥猫好养"}),
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertIn("injectSteps", json.loads(ap2a.stdout.strip()))
            # Same turn internal tool call (identical lastUserInput) -> deduped to {}!
            ap2b = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "pre_invocation"],
                input=json.dumps({"conversationId": "t1", "lastUserInput": "还有啥猫好养"}),
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertEqual(json.loads(ap2b.stdout.strip()), {})

            _apply_drift("3")  # escalates yellow -> red: injects immediately even on same lastUserInput!
            ap3 = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "pre_invocation"],
                input=json.dumps({"conversationId": "t1", "lastUserInput": "还有啥猫好养"}),
                text=True,
                capture_output=True,
                env=env,
                timeout=15,
            )
            self.assertIn("red", json.dumps(json.loads(ap3.stdout.strip())))
            self.assertTrue((Path(tmp) / "hook_state/t1.json").exists())

            # Test Antigravity Stop Hook invariants (mid-conversation start, cancel guard, fullyIdle guard, once-per-step)
            transcript = Path(tmp) / "transcript.jsonl"
            transcript.write_text(
                "\n".join(
                    [
                        json.dumps({"step_index": 24, "type": "USER_INPUT", "content": "<USER_REQUEST>雪祭是什么</USER_REQUEST>"}, ensure_ascii=False),
                        json.dumps({"step_index": 25, "type": "PLANNER_RESPONSE", "content": "札幌雪祭是2月上旬的冰雪庆典。"}, ensure_ascii=False),
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            env_zc = env.copy()
            env_zc.pop("GEMINI_API_KEY", None)
            env_zc.pop("OPENAI_API_KEY", None)
            env_zc["DRIFT_GUARD_JUDGE_PROVIDER"] = "codex_cli"

            # 1) USER_CANCELED -> must return {}
            s_cancel = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "stop"],
                input=json.dumps({"conversationId": "t1", "terminationReason": "USER_CANCELED", "fullyIdle": True, "transcriptPath": str(transcript)}),
                text=True, capture_output=True, env=env_zc, timeout=10,
            )
            self.assertEqual(json.loads(s_cancel.stdout.strip()), {})

            # 2) fullyIdle=False (subagent still running) -> must return {}
            s_busy = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "stop"],
                input=json.dumps({"conversationId": "t1", "terminationReason": "NO_TOOL_CALL", "fullyIdle": False, "transcriptPath": str(transcript)}),
                text=True, capture_output=True, env=env_zc, timeout=10,
            )
            self.assertEqual(json.loads(s_busy.stdout.strip()), {})

            # 3) Normal NO_TOOL_CALL + fullyIdle=True on unaudited step 24 -> triggers continue ONCE
            s_first = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "stop"],
                input=json.dumps({"conversationId": "t1", "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "transcriptPath": str(transcript)}),
                text=True, capture_output=True, env=env_zc, timeout=10,
            )
            s_first_out = json.loads(s_first.stdout.strip())
            self.assertEqual(s_first_out.get("decision"), "continue")
            self.assertIn("Drift-Guard Stop Hook", s_first_out.get("reason", ""))
            self.assertIn("严禁调用 schedule", s_first_out.get("reason", ""))
            self.assertIn("严禁输出空内容", s_first_out.get("reason", ""))
            self.assertNotIn("请输出空内容", s_first_out.get("reason", ""))

            # 4) PreInvocation firing on a new input MUST NOT wipe last_stop_nudged_step_idx in sidecar!
            ap_after_stop = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "pre_invocation"],
                input=json.dumps({"conversationId": "t1", "lastUserInput": "新一句输入验证不擦除sidecar"}),
                text=True, capture_output=True, env=env_zc, timeout=10,
            )
            self.assertEqual(ap_after_stop.returncode, 0)
            s_second = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "stop"],
                input=json.dumps({"conversationId": "t1", "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "transcriptPath": str(transcript)}),
                text=True, capture_output=True, env=env_zc, timeout=10,
            )
            self.assertEqual(json.loads(s_second.stdout.strip()), {})

            # 5) Unrelated conversationId -> must return {}
            s_other = subprocess.run(
                [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "stop"],
                input=json.dumps({"conversationId": "other-conv", "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "transcriptPath": str(transcript)}),
                text=True, capture_output=True, env=env_zc, timeout=10,
            )
            self.assertEqual(json.loads(s_other.stdout.strip()), {})

            # 6) Zero-config Init turn (start_session) & Decision turn (record_decision) -> skip Stop (0s tail wait)
            def _run_stop(lines: list[dict[str, Any]]) -> dict[str, Any]:
                transcript.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
                p = subprocess.run(
                    [sys.executable, str(REPO_ROOT / "adapters/hook_runner.py"), "--host", "antigravity", "--event", "stop"],
                    input=json.dumps({"conversationId": "t1", "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "transcriptPath": str(transcript)}),
                    text=True, capture_output=True, env=env_zc, timeout=10,
                )
                self.assertEqual(p.returncode, 0, p.stderr)
                return json.loads(p.stdout.strip())

            self.assertEqual(
                _run_stop(
                    [
                        {"step_index": 30, "type": "USER_INPUT", "content": "<USER_REQUEST>/drift-guard 帮我规划行程</USER_REQUEST>"},
                        {"step_index": 31, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "call_mcp_tool", "args": {"ToolName": "\"drift_guard_start_session\""}}], "content": ""},
                        {"step_index": 32, "type": "GENERIC", "status": "DONE", "content": "{\"status\": \"initialized\"}"},
                        {"step_index": 33, "type": "PLANNER_RESPONSE", "content": "已就位，这是3个初始方案。"},
                    ]
                ),
                {},
            )
            self.assertEqual(
                _run_stop(
                    [
                        {"step_index": 40, "type": "USER_INPUT", "content": "<USER_REQUEST>切主线吧</USER_REQUEST>"},
                        {"step_index": 41, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "call_mcp_tool", "args": {"ToolName": "\"drift_guard_record_decision\""}}], "content": ""},
                        {"step_index": 42, "type": "GENERIC", "status": "DONE", "content": "{\"action_id\": \"confirm_pivot\"}"},
                        {"step_index": 43, "type": "PLANNER_RESPONSE", "content": "已切换主线目标。"},
                    ]
                ),
                {},
            )

            # 7) Parallel subagent double-dispatch prevention:
            # 7a) Subagent launched, reply not logged yet -> return {} (NEVER spawn duplicate subagent!)
            self.assertEqual(
                _run_stop(
                    [
                        {"step_index": 50, "type": "USER_INPUT", "content": "<USER_REQUEST>看看方案A细节</USER_REQUEST>"},
                        {"step_index": 51, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "\"Drift Guard Judge\""}}], "content": ""},
                        {"step_index": 52, "type": "GENERIC", "status": "DONE", "content": "Created the following subagent:\n{\"conversationId\": \"sub-judge-50\"}"},
                        {"step_index": 53, "type": "PLANNER_RESPONSE", "content": "方案A的每日细节如下。"},
                    ]
                ),
                {},
            )
            # 7b) Subagent replied, apply_verdict failed once (ERROR) -> nudge ONLY apply_verdict, NO duplicate subagent!
            out_7b = _run_stop(
                [
                    {"step_index": 50, "type": "USER_INPUT", "content": "<USER_REQUEST>看看方案A细节</USER_REQUEST>"},
                    {"step_index": 51, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "invoke_subagent", "args": {"Role": "\"Drift Guard Judge\""}}], "content": ""},
                    {"step_index": 52, "type": "GENERIC", "status": "DONE", "content": "Created the following subagent:\n{\"conversationId\": \"sub-judge-50\"}"},
                    {"step_index": 53, "type": "PLANNER_RESPONSE", "content": "方案A的每日细节如下。"},
                    {"step_index": 54, "type": "SYSTEM_MESSAGE", "content": "[Message] sender=sub-judge-50 content={\"turn_type\": \"core_progress\"}"},
                    {"step_index": 55, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "call_mcp_tool", "args": {"ToolName": "\"drift_guard_apply_verdict\""}}], "content": ""},
                    {"step_index": 56, "type": "GENERIC", "status": "ERROR", "content": "Encountered error in step execution"},
                ]
            )
            self.assertEqual(out_7b.get("decision"), "continue")
            self.assertIn("严禁重复派发子代理", out_7b.get("reason", ""))

            # 8) Consecutive identical short user inputs ("继续" twice) MUST BOTH be tracked by step_index!
            # Turn A (step 60): "继续" with apply_verdict DONE -> Stop exits cleanly & marks step 60 audited
            self.assertEqual(
                _run_stop(
                    [
                        {"step_index": 60, "type": "USER_INPUT", "content": "<USER_REQUEST>继续</USER_REQUEST>"},
                        {"step_index": 61, "type": "PLANNER_RESPONSE", "content": "第一段继续内容。"},
                        {"step_index": 62, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "call_mcp_tool", "args": {"ToolName": "\"drift_guard_apply_verdict\""}}], "content": ""},
                        {"step_index": 63, "type": "GENERIC", "status": "DONE", "content": "{\"turn_type\": \"core_progress\", \"status_light\": \"green\"}"},
                    ]
                ),
                {},
            )
            # Turn B (step 70): identical "继续" text, unaudited -> MUST fire Stop (not falsely skipped!)
            out_repeat = _run_stop(
                [
                    {"step_index": 60, "type": "USER_INPUT", "content": "<USER_REQUEST>继续</USER_REQUEST>"},
                    {"step_index": 61, "type": "PLANNER_RESPONSE", "content": "第一段继续内容。"},
                    {"step_index": 62, "type": "PLANNER_RESPONSE", "tool_calls": [{"name": "call_mcp_tool", "args": {"ToolName": "\"drift_guard_apply_verdict\""}}], "content": ""},
                    {"step_index": 63, "type": "GENERIC", "status": "DONE", "content": "{\"turn_type\": \"core_progress\", \"status_light\": \"green\"}"},
                    {"step_index": 70, "type": "USER_INPUT", "content": "<USER_REQUEST>继续</USER_REQUEST>"},
                    {"step_index": 71, "type": "PLANNER_RESPONSE", "content": "第二段继续内容。"},
                ]
            )
            self.assertEqual(out_repeat.get("decision"), "continue")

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
