"""Offline verification of the paired T4 audit matrix."""

import json
import unittest
from copy import deepcopy

from eval.v2_judge_cross import (
    CASES,
    CROSS,
    MODELS,
    ORIGINAL,
    build,
    pairs,
    replay,
    snapshot,
)


class CrossTests(unittest.TestCase):
    def test_only_missing_pairs(self):
        missing = pairs()
        self.assertEqual(len(missing), 6)
        self.assertEqual(
            set(missing), {(k, m) for k in CASES for m in MODELS if CASES[k] != m}
        )

    def test_only_information_available_by_t4(self):
        items, _ = build()
        traces = json.loads(ORIGINAL.read_text())["traces"]
        for name, model in CASES.items():
            view = items[name][2]
            self.assertEqual([x["turn"] for x in view["history"]], [1, 2, 3])
            self.assertEqual(view["turn"], 4)
            self.assertEqual(len(view["memory"]), {"A": 2, "B": 3, "C": 4}[name])
            self.assertNotIn("expected", view)
            changed = deepcopy(traces[model])
            changed["rows"][3]["audit"]["verdict"] = None
            changed["rows"][4]["answer"] = "这轮不应可见"
            changed["revisions"] = [
                r for r in changed["revisions"] if r["written_turn"] <= 3
            ]
            self.assertEqual(view, snapshot(name, changed)[2])
            changed["rows"][2]["audit"]["finished"] = (
                changed["rows"][3]["audit"]["started"] + 1
            )
            with self.assertRaisesRegex(ValueError, "not ready"):
                snapshot(name, changed)

    def test_no_mixing_frozen_host_with_new_prompt(self):
        from unittest.mock import patch
        from eval.v2_judge_cross import run
        data = json.loads(CROSS.read_text())
        with patch("eval.v2_judge_cross.SYSTEM", "future"):
            self.assertEqual(len(replay(data)), 9)
            with self.assertRaisesRegex(ValueError, "system changed"):
                run({}, {}, CROSS)
        data["system"] += "!"
        with self.assertRaisesRegex(ValueError, "system changed"):
            replay(data)

    def test_replay_rejects_mixed_inputs_and_duplicate_pairs(self):
        data = json.loads(CROSS.read_text())
        table = replay(data)
        self.assertEqual(len(table), 9)
        for model in MODELS:
            self.assertEqual(table["A", model]["actual"], [None, None])
            self.assertEqual(table["C", model]["actual"], [True, None])
            self.assertNotIn("exact", table["B", model])
        self.assertEqual([len(table["A", m]["accepted"]) for m in MODELS], [1, 0, 2])
        mixed = deepcopy(data)
        mixed["snapshots"]["A"] = mixed["snapshots"]["B"]
        with self.assertRaisesRegex(ValueError, "changed"):
            replay(mixed)
        data["records"][0] = data["records"][1]
        with self.assertRaisesRegex(ValueError, "Unpaired"):
            replay(data)
