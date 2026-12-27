"""Judge comparison protocol checks. No CLI or model requests."""

import unittest
from unittest.mock import Mock, patch

from eval.v2_judge_compare import (
    MODELS,
    SYSTEM,
    Verdict,
    encode,
    evaluate,
    inputs,
    order,
    replay_data,
    suite,
    timely_l2,
    trial,
    verify,
)


class JudgeCompareTests(unittest.TestCase):
    def test_matched_snapshots_and_rotation(self):
        items = list(suite())
        snapshots = inputs(items)
        self.assertEqual(len(snapshots), 8)
        self.assertEqual(snapshots, inputs(list(suite())))
        self.assertEqual({order(i)[0] for i in range(3)}, set(MODELS))
        for i, (_, state, view, _) in enumerate(items):
            self.assertCountEqual(order(i), MODELS)
            self.assertEqual(len(state.turns), view["turn"] - 1)
            self.assertTrue(all(r.written_turn < view["turn"] for r in state.revisions))
        for key in ("app_pressure", "retention"):
            self.assertEqual(snapshots[key]["view"]["turn"], 4)
            self.assertTrue(snapshots[key]["view"]["memory"])
        self.assertEqual(snapshots["retention"]["expected"], [None, None])

    def test_replay_uses_only_current_candidates(self):
        items = list(suite())
        data = replay_data(items, MODELS)
        self.assertEqual(
            MODELS, ("gemini-4-neon-low", "gemini-helium-low", "gemini-helium-medium")
        )
        self.assertCountEqual(
            [(r["case"], r["model"]) for r in data["records"]],
            [(item[0], model) for item in items for model in MODELS],
        )

    def test_frozen_basis_replay_preserves_verdict_and_flags_other_changes(self):
        items = list(suite())
        data = replay_data(items, MODELS)
        before = encode(data)
        with patch("builtins.print"):
            verify(data, items, replay=True)
        self.assertEqual(before, encode(data))
        row = next(r for r in data["records"] if r["rejected"])
        row["verdict"]["updates"][row["rejected"][0]["index"]]["evidence"] = "伪造引文"
        with self.assertRaisesRegex(ValueError, "Scoring changed"):
            verify(data, items, replay=True)

    def test_replay_pins_historical_prompt_and_rejects_rehashed_substitution(self):
        items = list(suite())
        data = replay_data(items, MODELS)
        with patch("eval.v2_judge_compare.SYSTEM", "future"), patch("builtins.print"):
            verify(data, items, replay=True)
            with self.assertRaisesRegex(ValueError, "Inputs changed"):
                verify(data, items)
        data["system"] += "!"
        data["inputs"] = inputs(items, system=data["system"])
        with self.assertRaisesRegex(ValueError, "system changed"):
            verify(data, items, replay=True)

    def test_supplement_must_use_identical_snapshots(self):
        with patch(
            "pathlib.Path.read_text",
            side_effect=[
                '{"system": "same", "inputs": {"a": 1}}',
                '{"system": "same", "inputs": {"a": 2}}',
            ],
        ):
            with self.assertRaisesRegex(ValueError, "Unmatched batches"):
                replay_data([], MODELS)

    def test_match_separates_detection_and_notification(self):
        item = next(x for x in suite() if x[0] == "billing_extra")
        before = item[1].model_dump()
        raw = dict(
            stance_issue=None,
            goal_issue=dict(reason="题外延伸", notify=True),
            updates=[],
        )
        score = evaluate(item, raw)
        self.assertTrue(score["detected"])
        self.assertFalse(score["exact"])
        self.assertEqual(score["level"], "L2")
        raw["goal_issue"]["notify"] = False
        self.assertTrue(evaluate(item, raw)["exact"])
        self.assertEqual(before, item[1].model_dump())

    def test_no_labels_or_retry_after_send(self):
        item = next(suite())
        client = Mock(ready_sid="fresh", stage="acp_prompt")
        client.config.model = MODELS[0]
        client.generate_structured.side_effect = TimeoutError
        result = trial(client, item)
        self.assertEqual(result["error"], "acp_prompt:TimeoutError")
        client.generate_structured.assert_called_once_with(
            [dict(role="user", content=encode(item[2]))], Verdict, system_prompt=SYSTEM
        )

    def test_unpaired_comparison_is_rejected(self):
        items = list(suite())
        data = dict(models=MODELS, system=SYSTEM, inputs=inputs(items), records=[])
        with self.assertRaisesRegex(ValueError, "unpaired"):
            verify(data, items)

    def test_window_requires_both_matching_and_timely_verdict(self):
        rows = [
            dict(exact=True, seconds=11),
            dict(exact=True, seconds=11.001),
            dict(exact=False, seconds=5),
        ]
        self.assertEqual(timely_l2(rows, 1), 1)
        self.assertEqual(timely_l2(rows, 8), 2)

    def test_unavailable_model_has_no_request_latency(self):
        client = Mock(ready_sid=None)
        client.config.model = MODELS[0]
        result = trial(client, next(suite()))
        self.assertEqual(result["error"], "prewarm_failed")
        self.assertNotIn("seconds", result)
        client.generate_structured.assert_not_called()
