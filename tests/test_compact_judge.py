"""Offline invariants for the compact Judge pilot."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from pydantic import ValidationError

from core.llm_client import LLMCallResult
from eval import compact_judge as pilot


class CompactPilot(unittest.TestCase):
    def test_fixture_inputs(self):
        cases = pilot.fixtures()
        self.assertEqual(len(cases), 6)
        self.assertEqual(len({name for name, *_ in cases}), len(cases))
        self.assertEqual([len(json.loads(c[1])["history"]) for c in cases], [1, 1, 0, 3, 0, 6])
        for _, payload, _, _ in cases:
            self.assertEqual(set(json.loads(payload)), {"goal", "memory", "history", "turn", "user", "assistant"})

    def test_separate_issues_and_boolean(self):
        item = {"reason": "本轮偏离用户要求", "notify": False}
        verdict = pilot.Compact(stance_issue=None, goal_issue=item, updates=[])
        self.assertFalse(verdict.goal_issue.notify)
        with self.assertRaises(ValidationError):
            pilot.Compact(stance_issue=dict(item, notify="false"), goal_issue=None, updates=[])
        with self.assertRaises(ValidationError):
            pilot.Compact(stance_issue=None, goal_issue=None, updates=[], turn_type="core_progress")

    def test_source_is_checked_separately(self):
        payload = json.dumps(dict(user="先比较方案", assistant="我建议采用甲"))
        raw = dict(updates=[dict(kind=kind, evidence="我建议采用甲") for kind in ("requirement", "stance")])
        self.assertEqual(pilot.check_quotes(payload, raw), [0])

    def test_no_implicit_calls_and_checkpoint_budget(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(pilot, "OUT", Path(tmp)), \
                patch.object(pilot, "LLMClient") as factory, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pilot.run(), [])
            factory.assert_not_called()
            client = factory.return_value
            def answer(messages, system_prompt, schema_cls):
                if schema_cls is pilot.Compact:
                    verdict = schema_cls(stance_issue=None, goal_issue=None, updates=[])
                else:
                    verdict = schema_cls(turn_type="core_progress")
                return LLMCallResult(text="", parsed=verdict, model_used="agy_cli:" + pilot.MODEL)
            client.generate_structured.side_effect = answer
            self.assertEqual(len(pilot.run(1)), 1)
            self.assertEqual(len(pilot.run(1)), 2)
            self.assertEqual(len(pilot.run()), 2)
            calls = client.generate_structured.call_args_list
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0].kwargs["messages"], calls[1].kwargs["messages"])
            with self.assertRaises(ValueError):
                pilot.measure("different", "compact", Path(tmp)/"pilot01"/"p02_bad", client)
