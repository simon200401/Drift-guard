"""Offline checks for the continuous Judge comparison. No model calls."""

import json
import tempfile
from copy import deepcopy
import unittest
from pathlib import Path
from unittest.mock import patch

from eval.v2_judge_host import (
    GAPS,
    MODELS,
    WAIT,
    ROOT,
    configure,
    host,
    questions,
    summarize,
)


class HostComparison(unittest.TestCase):
    def test_only_user_prompts_and_one_activation(self):
        users = questions()
        self.assertEqual(GAPS, (0, 8, 8, 8, 1, 8, 8))
        self.assertEqual(len(users), len(GAPS))
        prompts = [host.message("guard", i, u) for i, u in enumerate(users, 1)]
        self.assertEqual(sum(u.count(host.ACTIVATE) for u in prompts), 1)
        self.assertIn("两个室友", prompts[3])
        self.assertIn("工期改成三周", prompts[5])
        self.assertIn("账本", prompts[6])
        self.assertNotIn("L2", "".join(prompts))

    def test_isolated_settings_and_instrumented_hook(self):
        self.assertEqual(host.MODEL, "gemini-helium-low")
        for model in MODELS:
            with self.subTest(model=model), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = root / ".gemini/config/plugins/drift-guard/hooks.json"
                path.parent.mkdir(parents=True)
                hook = dict(timeout=15, command="test wait hook")
                path.write_text(
                    json.dumps({"drift-guard-governor": {"PreInvocation": [hook]}})
                )
                with patch.object(host, "setup", return_value=(["agy"], {})):
                    cmd, env = configure(root, "guard", model, root)
                self.assertEqual(cmd, ["agy"])
                self.assertEqual(env["DRIFT_GUARD_JUDGE_MODEL"], model)
                self.assertEqual(env["DRIFT_GUARD_WAIT_SECONDS"], str(WAIT))
                wrapped = json.loads(path.read_text())["drift-guard-governor"][
                    "PreInvocation"
                ][0]
                self.assertEqual(wrapped["timeout"], 15)
                self.assertTrue(wrapped["command"].endswith("monitor test wait hook"))

    def test_host_replay_distinguishes_late_and_delivered(self):
        traces = json.loads(
            (ROOT / "eval/reports/v2_judge_host/results.json").read_text()
        )["traces"]
        for model, ready, on_time, delivered in zip(
            MODELS, (1, 4, 3), (5, 6, 6), (0, 0, 1)
        ):
            s = summarize(traces[model], model)
            self.assertEqual(
                (
                    s["completed"],
                    s["eligible"],
                    s["before_input"],
                    s["before_hook_end"],
                ),
                (7, 6, ready, on_time),
            )
            self.assertEqual(
                [s[k] for k in ("claims", "hook_injections", "transcript_injections")],
                [delivered] * 3,
            )
        self.assertEqual(traces[MODELS[0]]["rows"][3]["audit"]["status"], "historical")
        r = deepcopy(traces[MODELS[-1]])
        r["rows"][4]["injections"] = None
        self.assertIsNone(summarize(r, MODELS[-1])["transcript_injections"])
        with self.assertRaisesRegex(ValueError, "model mismatch"):
            summarize(r, MODELS[0])
