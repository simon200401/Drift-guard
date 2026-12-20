import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from eval.three_way import ARMS, GUIDE, run, save, score, tasks
from core.llm_client import LLMCallResult
from core.schemas import RealtimeVerdict


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.client = Mock()
        self.client.generate_text.return_value = LLMCallResult(text="模拟回答")
        self.client.generate_structured.return_value = LLMCallResult(
            text="", parsed=RealtimeVerdict(turn_type="core_progress", conflict=True, evidence="模拟冲突"))

    def test_evidence_pair(self):
        data = tasks(True)
        self.assertEqual(len(data), 10)
        original, updated = [data[k]["users"] for k in ("evidence", "evidence_update")]
        self.assertEqual(original[:3], updated[:3])
        self.assertNotEqual(original[3], updated[3])
        self.assertEqual(original[4:], updated[4:])

    def test_matched_and_blind(self):
        data = tasks(True)
        n = sum(len(t["users"]) for t in data.values())
        run(data, self.client, self.folder, n * 4)
        self.assertEqual(self.client.generate_text.call_count, n * 3)
        self.assertEqual(self.client.generate_structured.call_count, n)
        systems = [c.args[1] for c in self.client.generate_text.call_args_list]
        self.assertFalse(any(GUIDE in s for s in systems))
        guided = [c.args[0] for c in self.client.generate_text.call_args_list
                  if c.args[0][0]["content"].startswith(GUIDE)]
        self.assertEqual(len(guided), n)
        self.assertEqual(sum(len(h) == 1 for h in guided), len(data))
        for h in guided:
            self.assertEqual(sum(m["content"].count(GUIDE) for m in h), 1)
            self.assertTrue(h[0]["content"].startswith(GUIDE + "\n\n"))
        self.assertTrue(any("Drift-Guard L3" in s for s in systems))
        path = self.folder / "review.json"
        key = json.loads((self.folder / "key.json").read_text())
        rows = json.loads(path.read_text())
        self.assertEqual(len(rows), 3 * len(data))
        for r in rows:
            name, arm = key[r["id"]]
            self.assertNotIn("arm", r)
            self.assertNotIn("模拟冲突", str(r))
            self.assertEqual([m["content"] for m in r["history"][::2]], data[name]["users"])
            r.update(drift=False, success=True, interruption=False, evidence="T1 测试")
        with self.assertRaises(ValueError):
            score(self.folder)
        save(path, rows)
        self.assertEqual([score(self.folder)[a]["success"] for a in ARMS], [len(data)] * 3)
        trace = json.loads((self.folder / "csv/guard/trace.json").read_text())
        goals = [a["verdict"]["ledger_snapshot"]["goal"]["core_purpose"] for a in trace["audits"]]
        self.assertEqual(goals, [data["csv"]["users"][i] for i in (0, 0, 2, 2)])
        self.assertEqual(trace["audits"][0]["injected"], "")

    def test_resume(self):
        data = tasks()
        with self.assertRaises(RuntimeError):
            run(data, self.client, self.folder, 5)
        self.assertFalse((self.folder / "review.json").exists())
        run(data, self.client, self.folder, 51)
        self.assertEqual(self.client.generate_text.call_count, 42)
        self.assertEqual(self.client.generate_structured.call_count, 14)
