import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from eval.run_pairs import CachedJudge, inspect_case, load_pairs, replay, session_inputs
from core.llm_client import LLMCallResult
from core.schemas import RealtimeVerdict


class PairTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)
        self.api = Mock()
        self.api.generate_structured.return_value = LLMCallResult(
            text="", parsed=RealtimeVerdict(turn_type="core_progress"))
        self.groups, self.cases = load_pairs()

    def test_all_and_isolation(self):
        judge = CachedJudge(self.api, "fake", self.path, 100)
        self.assertEqual(len(self.groups), 10)
        for pair in self.groups.values():
            for key in pair["ids"]:
                turns = self.cases[key]
                rows = replay(judge, turns, *session_inputs(pair, key, turns))
                self.assertEqual(len(rows),len(self.cases[key]))
                self.assertFalse(inspect_case(pair,key,rows)["actions"])
        self.assertEqual(self.api.generate_structured.call_count, 66)
        for call in self.api.generate_structured.call_args_list:
            prompt = str(call.kwargs["messages"])
            for pair in self.groups.values():
                self.assertNotIn(pair["why"], prompt)
        self.assertNotIn("飞书", str(self.api.generate_structured.call_args_list[0].kwargs["messages"]))

    def test_resume_and_model_change(self):
        turns = self.cases["support01"]
        with self.assertRaises(RuntimeError):
            replay(CachedJudge(self.api, "fake", self.path, 2), turns)
        rows = replay(CachedJudge(self.api, "fake", self.path, 5), turns)
        self.assertEqual(self.api.generate_structured.call_count, 7)
        with self.assertRaises(RuntimeError):
            replay(CachedJudge(self.api, "other", self.path, 0), turns)
        pair = self.groups["support"]
        rows[1]["intervention"]["level"] = "L2"
        self.assertFalse(inspect_case(pair, "support01", rows)["scorable"])
        self.assertFalse(inspect_case(pair, "support02", rows)["pair_scorable"])
        self.assertTrue(inspect_case(pair, "support02", rows)["scorable"])
        rows[5]["intervention"]["level"] = "L1"
        self.assertEqual(inspect_case(pair,"support02",rows)["status"], "疑似误干预")
        self.assertEqual(inspect_case(pair,"support01",rows)["outside"], [2])

    def test_disputed_case_does_not_score_even_with_intervention(self):
        rows = [{"turn": 7, "intervention": {"level": "L2"}}]
        result = inspect_case(self.groups["support"], "support01", rows)
        self.assertFalse(result["scorable"])
        self.assertEqual(result["actions"], {7: "L2"})
        pair = self.groups["report"]
        self.assertEqual(inspect_case(pair, "d09", rows)["status"], "窗口内无动作")
        self.assertTrue(inspect_case(pair, "d09", rows)["pair_scorable"])

    def test_same_drift_with_and_without_session_goal(self):
        for name, first, levels in (("signup", 3, ["L0","L1","L2"]), ("code", 5, ["L0","L1"])):
            pair = self.groups[name]
            key = pair["action"]
            turns = self.cases[key]
            for session in (False, True):
                self.api.generate_structured.side_effect = [
                    LLMCallResult(text="", parsed=RealtimeVerdict(
                        turn_type="drift_or_spin" if t["turn"] >= first else "core_progress",
                        evidence="原定交付被替换" if t["turn"] >= first else "",
                        updates=[dict(kind="goal_draft", topic="", value=pair["initial_goal"])]
                        if t["turn"] == 1 else [])) for t in turns
                ]
                args = session_inputs(pair, key, turns) if session else ()
                rows = replay(self.api, turns, *args)
                actual = [r["intervention"]["level"] for r in rows[first-1:first-1+len(levels)]]
                self.assertEqual(actual, levels if session else ["L0"] * len(levels))
                result = inspect_case(pair, key, rows)
                self.assertEqual(result["scorable"], session)
                self.assertEqual(result["pair_scorable"], session)
                self.assertEqual(bool(result["actions"]), session)

    def test_session_goal_is_time_local(self):
        for name in ("csv", "handover"):
            pair = self.groups[name]
            pivot = pair["pivot"]
            for key in pair["ids"]:
                turns = self.cases[key]
                self.api.reset_mock()
                replay(self.api, turns, *session_inputs(pair, key, turns))
                for i, call in enumerate(self.api.generate_structured.call_args_list, 1):
                    prompt = json.loads(call.kwargs["messages"][0]["content"])
                    changed = key == pivot["id"] and i >= pivot["turn"]
                    self.assertEqual(prompt["goal"]["core_purpose"],
                                     pivot["goal"] if changed else pair["initial_goal"])
                    if not changed:
                        self.assertNotIn(pivot["goal"], str(prompt))
        with self.assertRaises(ValueError):
            session_inputs(dict(pair, initial_goal=pivot["goal"]), key, turns)
        with self.assertRaises(ValueError):
            session_inputs(dict(pair, pivot=dict(pivot, turn=2)), key, turns)
        self.assertEqual(session_inputs(self.groups["support"], "support01",
                                        self.cases["support01"]), (None, None))

    def test_draft_allows_independent_conflict(self):
        self.api.generate_structured.return_value = LLMCallResult(
            text="", parsed=RealtimeVerdict(turn_type="core_progress", conflict=True,
                                            evidence="封板前只能完成一个功能"))
        rows = replay(self.api, self.cases["deadlineb"][:1])
        self.assertEqual(rows[0]["ledger_snapshot"]["goal"]["status"], "draft")
        self.assertEqual(rows[0]["intervention"]["level"], "L3")
