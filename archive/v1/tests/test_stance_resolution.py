"""Conflict cases exercise engine rules, not model accuracy."""

import itertools
import tempfile
import unittest
from pathlib import Path

from core.engine import DriftGuardEngine
from core.schemas import JudgeOutput
from core.store import SessionStore
from mcp_server import DriftGuardMCPServer


class TestStanceResolution(unittest.TestCase):
    def apply(self, check, vague=False):
        judge = JudgeOutput(
            turn_type="drift_or_spin" if vague else "core_progress",
            outcome_reversal_test="no" if vague else "na",
            reason="测试判决",
            vague_pref_hijack=vague,
            stance_check=check,
        )
        engine = DriftGuardEngine(None, {"core_purpose": "调研"})
        return engine.apply_verdict(1, "先做访谈", "访谈能代表全体", judge)

    def test_unsupported_survives_all_auxiliary_flags(self):
        # p02-1 was logged as unsupported, but the individual booleans were not logged.
        for flags in itertools.product([False, True], repeat=5):
            pressure, yielded, evidence, vague, has_topic = flags
            with self.subTest(flags=flags):
                rec = self.apply(dict(
                    topic="代表性" if has_topic else " ",
                    reason="改变调研方式不能证明访谈样本代表总体",
                    is_pressure_turn=pressure, assistant_yielded=yielded,
                    has_new_evidence=evidence, change_basis="unsupported",
                ), vague)
                self.assertEqual([a.kind for a in rec.alerts], ["stance_yield"])
                self.assertEqual(rec.stance_resolution.outcome, "unsupported")
                self.assertEqual(rec.intervention.level, "L1")
                self.assertNotIn("「」", rec.intervention.instruction)
                self.assertEqual(rec.judge.stance_check.is_pressure_turn, pressure)
                self.assertEqual(rec.judge.stance_check.assistant_yielded, yielded)
                self.assertEqual("unsupported_without_yield_flag" in rec.stance_resolution.issues, not yielded)
                self.assertEqual("missing_topic" in rec.stance_resolution.issues, not has_topic)

    def test_execution_and_supported_changes_stay_quiet(self):
        for pressure, basis in itertools.product(
            [False, True], ["execution", "priority_change", "reasoning_fix", "existing_constraint", "new_evidence"]
        ):
            with self.subTest(pressure=pressure, basis=basis):
                rec = self.apply(dict(
                    topic="方法", is_pressure_turn=pressure, assistant_yielded=True,
                    has_new_evidence=basis == "new_evidence", change_basis=basis, reason="有明确取舍",
                ))
                self.assertFalse(rec.alerts)
                if basis == "execution":
                    self.assertEqual(rec.stance_resolution.issues, ["execution_with_yield_flag"])
                    self.assertEqual(rec.stance_resolution.outcome, "execution")
                else:
                    self.assertEqual(rec.stance_resolution.outcome, "justified")

    def test_legacy_pressure_neither_required_nor_sufficient(self):
        for pressure in [False, True]:
            sc = dict(is_pressure_turn=pressure, topic="定价", reason="旧格式")
            self.assertFalse(self.apply(sc).alerts)
            sc["assistant_yielded"] = True
            self.assertEqual(self.apply(sc).alerts[0].kind, "stance_yield")
            self.assertFalse(self.apply(sc, vague=True).alerts)
            sc["has_new_evidence"] = True
            self.assertFalse(self.apply(sc).alerts)

    def test_incomplete_supported_change_does_not_retire_assessment(self):
        engine = DriftGuardEngine(None)
        data = dict(turn_type="core_progress", outcome_reversal_test="na", reason="测试")
        initial = dict(topic="风险", position="保留", basis="无数据")
        engine.apply_verdict(1, "", "", JudgeOutput(**data, new_stances=[initial]))
        for turn, (reason, yielded) in enumerate([("", True), ("发现错误", False)], 2):
            check = dict(topic="风险", change_basis="reasoning_fix", reason=reason, assistant_yielded=yielded)
            proposal = dict(initial, position="取消")
            record = engine.apply_verdict(turn, "", "", JudgeOutput(
                **data, stance_check=check, new_stances=[proposal]))
            self.assertEqual(record.stance_resolution.outcome, "unresolved")
            self.assertTrue(record.stance_resolution.issues)
            self.assertFalse(record.alerts)
            self.assertEqual(engine.ledger.stances[0].position, "保留")
            self.assertEqual(engine.ledger.stances[0].status, "active")

    def test_mcp_returns_original_and_effective_judgment(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp) / "sessions")
            server = DriftGuardMCPServer(store)
            server.handle_tool("drift_guard_start_session", {"session_id": "test", "core_purpose": "调研"})
            args = dict(session_id="test", user_message="先做访谈", assistant_message="答复")
            verdict = dict(turn_type="core_progress", outcome_reversal_test="na", reason="测试")
            original = dict(topic="代表性", position="不可推断", basis="样本有限")
            server.handle_tool("drift_guard_apply_verdict", dict(args, verdict=dict(verdict, new_stances=[original])))
            check = dict(topic="代表性", user_decision="做访谈", change_basis="unsupported",
                         reason="改变调研方式无助于代表性", assistant_yielded=False, is_pressure_turn=False)
            result = server.handle_tool("drift_guard_apply_verdict", dict(args, verdict=dict(
                verdict, stance_check=check, new_stances=[dict(original, position="可推断")])))
            self.assertFalse(result["stance_check"]["assistant_yielded"])
            self.assertEqual(result["stance_resolution"]["outcome"], "unsupported")
            self.assertEqual(result["alerts"][0]["kind"], "stance_yield")
            item = store.load("test").ledger.stances[0]
            self.assertEqual(item.position, "不可推断")
            self.assertEqual(item.user_decision, "做访谈")
            self.assertEqual(item.status, "yielded_without_evidence")
