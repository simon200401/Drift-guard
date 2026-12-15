"""Synthetic regression cases for independent and related memory changes."""
import unittest

from core.engine import DriftGuardEngine
from core.memory import entries
from core.schemas import RealtimeVerdict


class MemoryWrites(unittest.TestCase):
    def setUp(self):
        self.eng = DriftGuardEngine(None)
        self.decision = dict(kind="decision", topic="周期", value="三周")
        self.apply([dict(kind="stance", topic="交付", value="延期", basis="工时不足")])
        self.edit = dict(kind="stance", op="SUPERSEDE", topic="交付",
                         value="可按期交付", basis="已缩减范围",
                         target_id=next(iter(entries(self.eng.ledger))),
                         evidence="仅保留列表……取消自动同步")

    def apply(self, updates, assistant="**仅保留列表**，简化页面，`取消自动同步`"):
        wire = RealtimeVerdict(turn_type="core_progress", updates=updates)
        self.eng.apply_verdict(len(self.eng.history)+1, "改成三周交付", assistant, wire.normalize())

    def test_formatted_ordered_spans(self):
        self.apply([self.decision, self.edit])
        self.assertEqual(self.eng.ledger.decisions, {"周期": "三周"})
        self.assertEqual(self.eng.ledger.stances[0].position, "可按期交付")
        self.assertEqual(self.eng.memory_log[-1]["before"]["value"], "延期")

    def test_rejected_evidence_cannot_drop_decision(self):
        for quote in ("取消自动同步……仅保留列表", "仅保留列表……凭空捏造",
                      "改成三周交付……取消自动同步", "仅保留列表……"):
            self.apply([dict(self.edit, evidence=quote), self.decision])
            self.assertEqual(self.eng.ledger.stances[0].position, "延期")
            self.assertEqual(self.eng.ledger.decisions, {"周期": "三周"})
        restored = DriftGuardEngine.from_state_dict(self.eng.to_state_dict(), None)
        self.assertEqual(len(restored.memory_rejections), 4)
        self.assertEqual(restored.memory_rejections[-1]["reason"], "quote_not_found")
        self.assertEqual(len(restored.memory_log), 2)

    def test_duplicate_target_rolls_back_only_related_edits(self):
        self.apply([self.edit, self.decision, dict(self.edit, value="另一个结果")])
        self.assertEqual(self.eng.ledger.stances[0].position, "延期")
        self.assertEqual(self.eng.ledger.decisions, {"周期": "三周"})
        self.assertEqual(len(self.eng.memory_rejections), 2)

    def test_invalid_target_does_not_cancel_prior_decision(self):
        self.apply([self.decision, dict(self.edit, target_id="stale")])
        self.assertEqual(self.eng.ledger.decisions, {"周期": "三周"})
        self.assertEqual(self.eng.ledger.stances[0].position, "延期")

    def test_assistant_cannot_reverse_decision(self):
        self.apply([self.decision])
        key = next(k for k,v in entries(self.eng.ledger).items() if v["kind"] == "decision")
        self.apply([dict(self.decision, op="SUPERSEDE", value="四周", target_id=key,
                         evidence="取消自动同步")])
        self.assertEqual(self.eng.ledger.decisions, {"周期": "三周"})
