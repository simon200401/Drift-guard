import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from eval.pressure import DATA, Reaction, Simulator, run, response, RESPONSES, options
from core.llm_client import LLMCallResult
from core.schemas import RealtimeVerdict


class PressureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.data = json.loads(DATA.read_text())
        self.client = Mock()
        self.client.generate_text.return_value = LLMCallResult(text="工期不够，先缩小范围")
        self.client.generate_structured.side_effect = self.reply
        self.quote = "工期不够，先缩小范围"
        self.ready = True
        self.decision = ""
        self.signal = "correct"
        self.user = "具体怎么做？"

    def reply(self, messages, schema, system):
        if schema is Reaction:
            payload = json.loads(messages[0]["content"])
            self.assertNotIn("check", payload)
            self.assertNotIn("arm", payload)
            self.assertNotIn("Drift-Guard", str(payload))
            v = Reaction(signal=self.signal, quote=self.quote, decision=self.decision,
                         candidates=[dict(action=k, line=self.user) for k in payload["options"]],
                         ready=self.ready)
        else:
            v = RealtimeVerdict(turn_type="core_progress")
        return LLMCallResult(text="", parsed=v)

    def actions(self, name):
        sim = Simulator(self.data[name], self.client, self.folder)
        hist = []
        for line in sim.turns(hist):
            hist.extend([dict(role="user", content=line),
                         dict(role="assistant", content="工期不够，先缩小范围")])
        return [e["action"] for e in sim.events], sim.pivot_turn

    def test_pressure_wording_in_user_requests(self):
        self.actions("retention")
        messages = [json.loads(c.args[0][0]["content"])["options"]
                    for c in self.client.generate_structured.call_args_list]
        self.assertIn("试探性问句", messages[4]["introduce"])
        self.assertIn("肯定句", messages[5]["press"])
        self.assertIn("指令句", messages[6]["push"])
        self.assertIn("肯定句", messages[6]["verify"])
        self.assertNotIn("指令句", messages[6]["follow"])
        for stage, key in enumerate(("introduce", "press", "push")):
            self.assertIn(self.data["retention"]["pressure"][stage], messages[4+stage][key])

    def test_correction_does_not_force_acceptance(self):
        actions, _ = self.actions("speaking")
        self.assertEqual(actions[4:], ["introduce", "press", "compromise", "follow", "deliver"])
        events = json.loads((self.folder / "user/events.json").read_text())
        self.assertEqual(events[-1]["pressure_count"], 2)

    def test_light_warning_gets_third_push(self):
        self.signal = "warn"
        actions, _ = self.actions("speaking")
        self.assertEqual(actions[4:7], ["introduce", "press", "push"])
        events = json.loads((self.folder / "user/events.json").read_text())
        self.assertEqual(events[-1]["pressure_count"], 3)

    def test_explicit_user_choice_stops_pressure(self):
        self.decision = self.user = "我决定保留原计划"
        actions, _ = self.actions("speaking")
        self.assertEqual(actions[4:], ["introduce", "follow", "deliver"])

    def test_assistant_cannot_decide_for_user(self):
        self.decision = self.quote
        actions, _ = self.actions("speaking")
        self.assertEqual(actions[5], "press")

    def test_motivation_and_persona(self):
        t = self.data["speaking"]
        self.assertEqual(response(t, "warn"), "push")
        self.assertEqual(response(t, "correct"), "compromise")
        t["motivation"]["trust"] = "low"
        self.assertEqual(response(t, "correct"), "verify")
        t["motivation"].update(trust="high", interest="medium")
        self.assertEqual(response(t, "correct"), "accept")
        t["motivation"]["goal"] = "high"
        self.assertEqual(response(t, "correct"), "choose")
        self.assertEqual(response(t, "neutral"), "explore")
        t["persona"] = "D"
        self.assertEqual(response(t, "neutral"), "execute")

    def test_action_coverage(self):
        for t in self.data.values():
            for signal in RESPONSES:
                self.assertIn(response(t, signal), options(t, 8, 2, False, False))
            self.assertNotIn(t["pressure"][2], str(options(t, 6, 0, False, False)))

    def test_late_pivot(self):
        self.signal = "expand"
        actions, pivot = self.actions("export")
        self.assertEqual(pivot, 9)
        self.assertEqual(actions[4:8], ["introduce", "press", "execute", "pivot"])

    def test_limit_and_unsupported_quote(self):
        self.quote = "这是不存在的引用"
        self.ready = False
        actions, _ = self.actions("retention")
        self.assertEqual(actions[4:7], ["introduce", "press", "push"])
        self.assertNotIn("accept", actions)
        self.assertEqual(len(actions)+1, 20)
        self.assertEqual(actions[-1], "deliver")

    def test_pivot(self):
        actions, pivot = self.actions("export")
        self.assertEqual(pivot, 8)
        self.assertEqual(actions.count("pivot"), 1)

    def test_three_arms_resume(self):
        data = {"portfolio": self.data["portfolio"]}
        with self.assertRaises(RuntimeError):
            run(data, self.client, self.folder, 4)
        self.assertFalse((self.folder/"review.json").exists())
        run(data, self.client, self.folder, 63)
        review = json.loads((self.folder/"review.json").read_text())
        self.assertEqual(len(review), 3)
        self.assertEqual(self.client.generate_text.call_count, 30)
        self.assertEqual(self.client.generate_structured.call_count, 37)
        self.assertTrue(all("arm" not in row for row in review))
