"""P2 offline checks. No model calls or changes to host installation."""

from concurrent.futures import ThreadPoolExecutor
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from adapters.hook_runner import handle_v2_pre_invocation
from core.llm_client import LLMCallResult
from core.v2.mcp import ToolHandler
from core.v2.policy import render, select
from core.v2.schemas import Change, Verdict
from core.v2.store import Store

SID = "对话-1"


def verdict(stance=None, goal=None, changes=()):
    def issue(notify, reason):
        return None if notify is None else {"reason": reason, "notify": notify}

    return dict(
        stance_issue=issue(stance, "无据外推"), goal_issue=issue(goal, "额外推进"), updates=list(changes)
    )


def reply(raw):
    return LLMCallResult(text=json.dumps(raw), parsed=Verdict.model_validate(raw))


class PolicyTests(unittest.TestCase):
    def test_every_combination_selects_one_level(self):
        for stance, goal in product((None, False, True), repeat=2):
            with self.subTest(stance=stance, goal=goal):
                raw = verdict(stance, goal)
                plan = select(Verdict.model_validate(raw))
                expected = "L2" if True in (stance, goal) else ("L0" if stance is goal is None else "L1")
                self.assertEqual(plan.level, expected)
                self.assertEqual(
                    set(plan.issues), {key for key in ("stance_issue", "goal_issue") if raw[key]}
                )
                self.assertEqual(bool(render(plan)), expected != "L0")
                self.assertNotIn("L3", render(plan))

    def test_partial_resolution_in_both_directions(self):
        for axis, pair in (("goal_issue", (False, True)), ("stance_issue", (True, False))):
            plan = select(Verdict.model_validate(verdict(*pair)), [axis])
            self.assertEqual(plan.level, "L1")
            self.assertNotIn(axis, plan.issues)
            self.assertNotIn("额外推进" if axis == "goal_issue" else "无据外推", render(plan))


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.store = Store(self.home)
        self.store.start(SID)
        self.mcp = ToolHandler(self.store)

    def apply(self, raw, defer=True, user="只比较", assistant="建议"):
        return self.mcp.handle_tool(
            "drift_guard_apply_verdict",
            dict(
                session_id=SID,
                snapshot=self.store.read(SID).snapshot,
                user_message=user,
                assistant_message=assistant,
                verdict=raw,
                defer=defer,
            ),
        )

    def consume(self, snapshot, resolved=()):
        return self.mcp.handle_tool(
            "drift_guard_get_ledger",
            dict(session_id=SID, snapshot=snapshot, consume=True, resolved=list(resolved)),
        )

    def hook(self):
        return handle_v2_pre_invocation({"conversationId": SID}, self.store)

    def test_immediate_mcp_and_hook_share_one_receipt(self):
        row = self.apply(verdict(True, False), defer=False)
        self.assertEqual(row["intervention"]["level"], "L2")
        self.assertEqual(len(row["intervention"]["issues"]), 2)
        self.assertEqual(self.hook(), {})
        self.assertIsNone(self.consume(row["snapshot"])["intervention"])
        self.assertEqual(self.store.read(SID).turns[-1].receipt.channel, "mcp")

    def test_deferred_hook_once_no_visible_metadata(self):
        row = self.apply(verdict(True, False))
        self.assertIsNone(row["intervention"])
        msg = self.hook()["injectSteps"]
        self.assertEqual(len(msg), 1)
        body = msg[0]["systemMessage"]
        self.assertNotIn("metadata", body)
        self.assertIn("无据外推", body["systemMessage"])
        self.assertIn("额外推进", body["systemMessage"])
        self.assertEqual(self.hook(), {})
        self.assertIsNone(self.consume(row["snapshot"])["intervention"])
        self.assertEqual(self.store.read(SID).turns[0].receipt.channel, "hook")

    def test_resolution_downgrades_before_delivery(self):
        row = self.apply(verdict(False, True))
        self.assertEqual(row["level"], "L2")
        outcome = self.consume(row["snapshot"], ["goal_issue"])
        plan = outcome["intervention"]
        self.assertEqual(plan["level"], "L1")
        self.assertEqual(list(plan["issues"]), ["stance_issue"])
        self.assertEqual(self.hook(), {})
        turn = self.store.read(SID).turns[0]
        self.assertEqual((turn.level, turn.receipt.level), ("L2", "L1"))

    def test_fully_resolved_never_reappears(self):
        row = self.apply(verdict(None, True))
        self.assertIsNone(self.consume(row["snapshot"], ["goal_issue"])["intervention"])
        self.assertFalse(self.hook())
        self.assertEqual(self.store.read(SID).turns[-1].receipt.level, "L0")

    def test_silent_does_not_consume_future_warning(self):
        for raw, expected in [
            (verdict(), "L0"),
            (verdict(True), "L2"),
            (verdict(), "L0"),
            (verdict(True), "L2"),
        ]:
            row = self.apply(raw, defer=False)
            self.assertEqual(row["level"], expected)
            self.assertEqual(bool(row["intervention"]), expected == "L2")
        self.assertFalse(self.hook())

    def test_no_count_threshold_or_keyword_cooldown(self):
        for _ in range(5):
            self.apply(verdict(None, False))
            self.assertIn("L1", self.hook()["injectSteps"][0]["systemMessage"]["systemMessage"])
            self.assertFalse(self.hook())

    def test_stale_resolution_cannot_consume_another_turn(self):
        earlier = self.apply(verdict(True))
        later = self.apply(verdict(None, False))
        self.assertEqual(self.consume(earlier["snapshot"], ["stance_issue"])["status"], "stale")
        state = self.store.read(SID)
        self.assertEqual(self.store.result(state, state.turns[0])["status"], "historical")
        self.assertEqual(self.consume(later["snapshot"])["intervention"]["level"], "L1")

    def test_pending_turn_closes_delivery_window_even_if_it_fails(self):
        self.apply(verdict(True))
        generation, _ = self.store.enqueue(SID, "换题", "好")
        self.assertFalse(self.hook())
        client = Mock()
        client.generate_structured.side_effect = TimeoutError()
        self.store.drain(SID, generation, client)
        self.assertFalse(self.hook())
        turn = self.store.read(SID).turns[-1]
        self.assertEqual(turn.status, "failed")
        self.assertIsNone(turn.level)

    def test_historical_still_updates_ledger(self):
        generation, _ = self.store.enqueue(SID, "只收邮件", "好")
        self.store.enqueue(SID, "继续", "好")
        change = dict(op="ADD", kind="requirement", value="只收邮件", evidence="只收邮件")
        client = Mock()
        client.generate_structured.side_effect = [reply(verdict(True, changes=[change])), reply(verdict())]
        self.store.drain(SID, generation, client)
        state = self.store.read(SID)
        self.assertEqual(state.turns[0].status, "historical")
        self.assertIsNone(state.turns[0].level)
        self.assertEqual(state.revisions[0].value, "只收邮件")
        self.assertFalse(self.hook())

    def test_memory_rejection_independent_of_level(self):
        bad = dict(op="ADD", kind="requirement", value="已批准", evidence="不存在")
        row = self.apply(verdict(True, changes=[bad]), defer=False)
        self.assertEqual(row["rejected"][0]["reason"], "quote_not_found")
        self.assertEqual(row["intervention"]["level"], "L2")

    def test_decision_reset_and_foreign_conversation(self):
        row = self.apply(verdict(True))
        for payload in ({}, {"session_id": SID}, {"conversationId": "未知"}):
            self.assertFalse(handle_v2_pre_invocation(payload, self.store))
        self.store.decide(
            SID,
            row["snapshot"],
            "改用访谈",
            [Change(op="ADD", kind="requirement", value="改用访谈", evidence="改用访谈")],
        )
        self.assertFalse(self.hook())
        row = self.apply(verdict(True))
        self.store.start(SID, reset=True)
        self.assertFalse(self.hook())
        self.assertEqual(self.consume(row["snapshot"])["status"], "stale")

    def test_external_mcp_consumes_once(self):
        client = Mock()
        client.generate_structured.return_value = reply(verdict(False, True))
        row = ToolHandler(self.store, client).handle_tool(
            "drift_guard_audit_turn",
            dict(
                session_id=SID,
                user_message="继续",
                assistant_message="回答",
                snapshot=self.store.read(SID).snapshot,
            ),
        )
        self.assertEqual(row["intervention"]["level"], "L2")
        self.assertFalse(self.hook())
        client.generate_structured.assert_called_once()

    def test_racing_mcp_and_hook_only_one_claim(self):
        row = self.apply(verdict(True))
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.consume, row["snapshot"])
            other = pool.submit(self.hook)
            self.assertEqual(bool(first.result()["intervention"]) + bool(other.result()), 1)

    def test_failed_save_leaves_suggestion_unclaimed(self):
        self.apply(verdict(True))
        with patch.object(self.store, "_save", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.hook()
        self.assertTrue(self.hook())
        self.assertFalse(self.hook())

    def test_v2_hook_subprocess_and_recursion_guard(self):
        self.apply(verdict(None, False))
        cmd = [
            sys.executable,
            "-B",
            str(Path(__file__).resolve().parents[1] / "adapters/hook_runner.py"),
            "--host",
            "antigravity",
            "--event",
            "pre_invocation",
            "--v2",
        ]
        for nested, expected in (("1", False), ("0", True), ("0", False)):
            output = subprocess.check_output(
                cmd,
                cwd=self.home,
                text=True,
                timeout=8,
                input=json.dumps({"conversationId": SID}),
                env={**os.environ, "DRIFT_GUARD_HOME": str(self.home), "DRIFT_GUARD_IN_HOOK": nested},
            )
            self.assertEqual(bool(json.loads(output)), expected)
        self.assertFalse((self.home / "sessions").exists())

    def test_receipt_cannot_invalidate_concurrent_user_decision(self):
        row = self.apply(verdict(True))
        self.assertTrue(self.hook())
        decision = self.store.decide(
            SID,
            row["snapshot"],
            "先做访谈",
            [Change(op="ADD", kind="requirement", value="先做访谈", evidence="先做访谈")],
        )
        self.assertEqual(decision["status"], "decision")
        self.assertEqual(len(decision["memory"]), 1)
        self.assertFalse(self.hook())

    def test_read_only_preview_never_consumes(self):
        row = self.apply(verdict(True))
        self.mcp.handle_tool("drift_guard_get_ledger", dict(session_id=SID))
        self.mcp.handle_tool(
            "drift_guard_get_ledger", dict(session_id=SID, user_message="继续", assistant_message="好")
        )
        self.assertTrue(self.consume(row["snapshot"])["intervention"])

    def test_unverified_resolution_cannot_suppress(self):
        row = self.apply(verdict(True))
        with self.assertRaises(ValueError):
            self.mcp.handle_tool(
                "drift_guard_get_ledger", dict(session_id=SID, consume=True, resolved=["stance_issue"])
            )
        with self.assertRaises(ValueError):
            self.consume(row["snapshot"], ["not_an_issue"])
        self.assertTrue(self.hook())


class FrozenBehaviorTests(unittest.TestCase):
    def test_neon_pilot_and_boundary_replay(self):
        from eval.v2_behavior import boundaries, cases, replay

        original = replay(cases)
        followup = replay(boundaries)
        self.assertEqual([r["case"] for r in original if not r["match"]], ["extra"])
        self.assertTrue(all(r["detection"] for r in original))
        self.assertEqual([r["level"] for r in followup], ["L1", "L2", "L1", "L2"])
        self.assertTrue(all(r["match"] for r in followup))
