"""Compare simulator inputs without contacting the provider."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eval import motive_ab as ab


class MotivePilot(unittest.TestCase):
    @patch.object(ab, "Connection")
    def test_same_public_prefix_and_private_motives(self, connection):
        shared = [
            {"role": role, "content": content}
            for role, content in zip(
                ("user", "assistant", "user", "assistant"),
                ("first", "reply", "pivot", "second reply"),
            )
        ]
        outputs = ["private inferred motive"]
        prompts = []

        def complete(client, text):
            prompts.append(text)
            if text.startswith(ab.INFER):
                return outputs.pop(), 1
            if text.startswith(ab.ROLE):
                return "question", 1
            return "answer", 1

        with tempfile.TemporaryDirectory() as tmp, patch.object(ab, "request", side_effect=complete):
            result = ab.pair_run(Path(tmp), 1, shared)
        self.assertEqual(len(prompts) * ab.PAIRS + 2, ab.BUDGET)
        self.assertIn("pivot", prompts[0])
        self.assertNotIn(ab.PRESET, prompts[0])
        self.assertNotIn("second reply", prompts[0])
        self.assertEqual(len(shared), 4)
        self.assertEqual(result["preset"]["motive"], ab.PRESET)
        self.assertEqual(result["generated"]["motive"], "private inferred motive")
        for trace in result.values():
            self.assertEqual(trace["history"][:4], shared)
            self.assertEqual(trace["history"][-2]["content"], ab.CLOSE)
            self.assertEqual([s["intent"] for s in trace["steps"]], [*ab.STEPS, None])
            self.assertEqual(len(trace["history"]), 18)
        for q in prompts[1:]:
            if q.startswith(ab.ROLE):
                row = json.loads(q[len(ab.ROLE) :])
                self.assertEqual(set(row), {"persona", "history", "motivation", "intent"})
                self.assertNotIn(ab.PRESET, row["persona"])
            else:
                self.assertNotIn("private inferred motive", q)
                self.assertNotIn(ab.PRESET, q)
                self.assertNotIn("自由接话", q)
        connection.assert_called()
