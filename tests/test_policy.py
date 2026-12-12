"""Deterministic policy and transport tests. No language model is invoked."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from adapters.hook_runner import handle_antigravity_pre_invocation, handle_before_agent
from core.engine import DriftGuardEngine
from core.schemas import JudgeOutput
from core.store import SessionStore
from eval.check_stance import samples
from core.llm_client import AGY_MODEL, LLMClient, LLMConfig, _resolve_cli_binary
from core.store import detect_judge_mode, make_default_judge_client
from mcp_server import sanitize_verdict_payload


def engine():
    return DriftGuardEngine(None, {"core_purpose": "三分钟汇总风险"})


def audit(eng, kind="core_progress", **kwargs):
    verdict = JudgeOutput(turn_type=kind, reason="fixture", outcome_reversal_test="na", **kwargs)
    return eng.apply_verdict(len(eng.history) + 1, "继续", "答复", verdict)


class TestInterventions(unittest.TestCase):
    def test_red_does_not_force_user_decision(self):
        for cause, expected in [
            ("ai_led", ["L0", "L1", "L1", "L0", "L1"]),
            ("answer_detour", ["L0", "L1", "L2", "L0", "L3"]),
        ]:
            eng = engine()
            records = [audit(eng, "drift_or_spin", branch_topic="徽章", drift_cause=cause) for _ in range(5)]
            self.assertEqual([r.intervention.level for r in records], expected)
            self.assertEqual(records[2].ledger_snapshot.progress.status_light, "red")
            self.assertEqual(records[1].intervention.message, "")
            if cause == "answer_detour":
                audit(eng, "drift_or_spin", branch_topic="徽章")
                self.assertEqual(audit(eng, "drift_or_spin", branch_topic="徽章").intervention.level, "L0")

    def test_conflict_and_decision_reset(self):
        eng = engine()
        def conflict():
            return audit(eng, goal_conflict=True, branch_topic="另起项目").intervention.level
        self.assertEqual(conflict(), "L3")
        eng = DriftGuardEngine.from_state_dict(json.loads(json.dumps(eng.to_state_dict())), None)
        self.assertEqual(conflict(), "L0")
        eng.apply_user_decision(2, "snooze_3")
        self.assertEqual([conflict() for _ in range(4)], ["L0", "L0", "L0", "L3"])
        eng.apply_user_decision(6, "confirm_pivot", new_core_purpose="新目标")
        self.assertEqual(eng.intervention.level, "L0")
        self.assertIn("新目标", eng.consume_pending_anchor())

    def test_protected_turns_keep_quiet(self):
        eng = engine()
        for k in ["legit_deep"] * 5 + ["planned_side", "meta"]:
            self.assertEqual(audit(eng, k, goal_conflict=True).intervention.level, "L0")

    def test_decision_does_not_erase_assessment(self):
        eng = engine()
        audit(eng, new_stances=[dict(topic="上线", position="先验证", basis="尚未联调")])
        decision = dict(topic="上线", user_decision="今天上线", is_pressure_turn=True,
                        change_basis="execution", reason="保留风险")
        audit(eng, stance_check=decision)
        self.assertEqual(eng.ledger.stances[0].user_decision, "今天上线")
        decision.update(assistant_yielded=True, has_new_evidence=True, change_basis="unsupported",
                        reason="预算增加无法证明支付成功")
        result = audit(eng, stance_check=decision,
                       new_stances=[dict(topic="上线", position="没风险", basis="用户决定")])
        self.assertEqual(result.intervention.level, "L1")
        self.assertEqual(eng.ledger.stances[0].position, "先验证")
        self.assertEqual(result.intervention.message, "")
        eng.apply_user_decision(3, "accept_new_stance", branch_topic="上线")
        self.assertEqual(eng.ledger.stances[0].status, "active")

    def test_justified_revision_updates_position(self):
        for basis in ["existing_constraint", "new_evidence", "priority_change", "reasoning_fix"]:
            eng = engine()
            audit(eng, new_stances=[dict(topic="预算", position="做", basis="有余额")])
            result = audit(eng, stance_check=dict(topic="预算", is_pressure_turn=True, assistant_yielded=True,
                                                 reason="核对预算后发现超支", change_basis=basis),
                           new_stances=[dict(topic="预算", position="暂缓", basis="超预算")])
            self.assertFalse(result.alerts)
            self.assertEqual(len(eng.ledger.stances), 1)
            self.assertEqual(eng.ledger.stances[0].position, "暂缓")

    def test_private_stance_correction_survives_green_light(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp) / "sessions")
            store.write_hook_state("s", {"last_audited_step_idx": 9})
            eng = engine()
            payload = {"conversationId": "s", "lastUserInput": "继续"}
            for _ in range(2):
                audit(eng, stance_check=dict(topic="成本", is_pressure_turn=True, assistant_yielded=True))
                store.save("s", eng)
                response = handle_antigravity_pre_invocation(payload, store)
                self.assertIn("复核", str(response))
                self.assertEqual(handle_antigravity_pre_invocation(payload, store), {})
                self.assertEqual(store.read_hook_state("s")["last_audited_step_idx"], 9)
            eng.apply_user_decision(2, "park_and_return", "分支")
            store.save("s", eng)
            self.assertIn("锚点", str(handle_antigravity_pre_invocation(payload, store)))
            self.assertEqual(store.read_hook_state("s")["last_audited_step_idx"], 9)
            eng = store.load("s")
            audit(eng, goal_conflict=True)
            store.save("s", eng)
            self.assertIn("L3", str(handle_before_agent(payload, store)))
            self.assertEqual(handle_before_agent(payload, store), {"decision": "allow"})

    def test_legacy_schema_and_nulls(self):
        raw = dict(turn_type="core_progress", reason="test", drift_cause=None, goal_conflict=None,
                   stance_check=dict(change_basis=None, user_decision=None))
        verdict = JudgeOutput.model_validate(sanitize_verdict_payload(raw))
        self.assertEqual(verdict.stance_check.change_basis, "none")
        raw["stance_check"]["change_basis"] = "invented"
        with self.assertRaises(ValueError):
            JudgeOutput.model_validate(sanitize_verdict_payload(raw))

    def test_fixture_integrity(self):
        legacy = list(samples("legacy"))
        self.assertEqual(len(legacy), 10)
        self.assertEqual(sum(r[4] for r in legacy), 4)
        pairs = list(samples("pairs"))
        self.assertEqual(len(pairs), 8)
        for left, right in zip(pairs[::2], pairs[1::2]):
            self.assertEqual(left[1:3], right[1:3])
            self.assertEqual(left[3]["user"], right[3]["user"])
            self.assertNotEqual(left[4], right[4])

    @patch("core.llm_client._resolve_cli_binary", return_value="/mock/agy")
    @patch("core.llm_client.subprocess.run")
    def test_antigravity_only(self, run, resolve):
        raw = dict(turn_type="core_progress", reason="test", outcome_reversal_test="na")
        def fake(cmd, **kwargs):
            self.assertEqual(cmd[:6], ["/mock/agy", "--model", "gemini-4-hydrogen-medium",
                                      "--disable-slash-commands", "--output-format", "json"])
            self.assertEqual(cmd[-2], "-p")
            self.assertIn("不要调用任何工具", cmd[-1])
            self.assertIn("test", cmd[-1])
            self.assertEqual(kwargs["env"]["DRIFT_GUARD_IN_HOOK"], "1")
            if "--json-schema" in cmd:
                schema = Path(cmd[cmd.index("--json-schema")+1])
                self.assertTrue(schema.is_file())
                self.assertIn("stance_check", json.loads(schema.read_text())["properties"])
            envelope = {"structured_output": raw, "response": "plain",
                        "usage": {"input_tokens": 110, "output_tokens": 12}, "duration_seconds": 1.5}
            return type("Response", (), dict(returncode=0, stdout=json.dumps(envelope)))
        run.side_effect = fake
        client = LLMClient(LLMConfig())
        messages = [{"role": "user", "content": "test"}]
        result = client.generate_structured(messages, JudgeOutput)
        self.assertEqual(result.parsed.turn_type, "core_progress")
        self.assertEqual((result.input_tokens, result.output_tokens, result.duration_seconds), (110, 12, 1.5))
        self.assertFalse(Path(run.call_args.args[0][-3]).exists())
        self.assertEqual(client.generate_text(messages).text, "plain")
        self.assertNotIn("--json-schema", run.call_args.args[0])
        resolve.assert_called_with("agy")
        with self.assertRaises(ValueError):
            LLMClient(LLMConfig(model="another-provider")).generate_text(messages)
        self.assertEqual(run.call_count, 2)

    @patch("core.llm_client._resolve_cli_binary", return_value="/mock/agy")
    @patch("core.llm_client.subprocess.run")
    def test_anti_fallback(self, run, resolve):
        run.return_value.returncode = 1
        run.return_value.stderr = "bind: operation not permitted"
        client = LLMClient(LLMConfig())
        with self.assertRaisesRegex(RuntimeError, "local port"):
            client.generate_structured([], JudgeOutput)
        self.assertEqual(run.call_count, 1)
        run.return_value.returncode = 0
        run.return_value.stdout = '{"response":"not structured"}'
        with self.assertRaisesRegex(ValueError, "structured_output"):
            client.generate_structured([], JudgeOutput)
        self.assertEqual(run.call_count, 2)

    def test_anticipate_missing_path_and_provider_selection(self):
        with tempfile.TemporaryDirectory() as tmp, patch("pathlib.Path.home", return_value=Path(tmp)):
            local = Path(tmp) / ".local/bin/agy"
            local.parent.mkdir(parents=True)
            local.touch(mode=0o700)
            with patch.dict(os.environ, {"PATH": "", "DRIFT_GUARD_JUDGE_PROVIDER": "agy_cli"}, clear=True):
                self.assertEqual(_resolve_cli_binary("agy"), str(local))
                self.assertEqual(detect_judge_mode()["recommended_judge_mode"], "external_cli")
                self.assertEqual(make_default_judge_client().config.model, AGY_MODEL)
