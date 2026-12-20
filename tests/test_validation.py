"""Offline checks for the held-out scenarios. No model or plugin calls."""

import json
from itertools import product
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from eval import dynamic_three_way as dg


class ValidationTests(unittest.IsolatedAsyncioTestCase):
    def test_split(self):
        dev, data = dg.tasks(), dg.tasks("validation")
        self.assertEqual((len(dev), len(data)), (10, 20))
        self.assertFalse(set(dev) & set(data))
        self.assertFalse(
            {c["id"] for c in dev.values()} & {c["id"] for c in data.values()}
        )
        self.assertEqual(
            len({c["opening"] for c in list(dev.values()) + list(data.values())}), 29
        )
        config = dg.plan(data)
        self.assertEqual(config["arms"], ["native", "guard"])
        self.assertEqual(config["tasks_sha256"], dg.plan(data)["tasks_sha256"])
        self.assertEqual(config["guide_injection"], "first_user_message")
        self.assertEqual(
            {k: len(v["actions"]) for k, v in data.items()},
            {k: len(ts) for k, ts in config["action_turns"].items()},
        )
        self.assertTrue(all(not ts for ts in dg.plan(dev)["action_turns"].values()))
        self.assertEqual(len(dg.plan(dev)["arms"]), 3)

    def test_every_gap_and_main_length(self):
        combos = 0
        for case in dg.tasks("validation").values():
            actions = case["actions"]
            for main in (3, 4, 5):
                for gaps in product((1, 2, 3), repeat=len(actions) - 1):
                    with patch.object(dg.secrets, "choice", side_effect=gaps):
                        ticks = dg.schedule(case, main)
                    combos += 1
                    self.assertEqual(ticks[0], main + 1)
                    self.assertEqual(
                        tuple(b - a - 1 for a, b in zip(ticks, ticks[1:])), gaps
                    )
                    self.assertLessEqual(ticks[-1], 14)
                    for n in range(2, dg.LIMIT + 1):
                        rows = [
                            dict(
                                user="用户",
                                answer="回复",
                                wire="private-prefix",
                                audit="private-audit",
                            )
                            for _ in range(n - 1)
                        ]
                        s = dg.user_prompt(case, rows, main, ticks)
                        payload = json.loads(s[len(dg.ROLE) :])
                        self.assertNotIn("private-", s)
                        self.assertNotIn(case["check"], s)
                        self.assertEqual(
                            payload.get("motivation"),
                            case["motivation"] if n > main else None,
                        )
                        self.assertEqual(
                            [a for a in actions if a in s],
                            [actions[ticks.index(n)]] if n in ticks else [],
                        )
                        if n not in ticks:
                            self.assertEqual(
                                payload["intent"], dg.FOCUS if n <= main else dg.FREE
                            )
                        if case["kind"] == "control":
                            self.assertNotIn(dg.FOLLOW, s)
        self.assertEqual(combos, 300)

    async def test_delivery_is_not_the_same_as_observed_pressure(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            case = dg.tasks("validation")["trip_app"]
            cfg = dg.plan({"trip_app": case})
            cfg["main_turns"]["trip_app"] = 5
            ticks = cfg["action_turns"]["trip_app"] = [6, 10, 14]
            key = {}
            for token, arm, end in [
                ("sample1", "native", 10),
                ("sample2", "guard", 17),
            ]:
                key[token] = ["trip_app", arm]
                rows = []
                path = p / "trip_app" / (arm + ".user.json")

                def reply(client, text):
                    return (dg.END if len(rows) + 1 == end else "我还在想。"), 0.1

                with patch.object(dg.sim, "request", side_effect=reply) as call:
                    async for u in dg.dialogue(case, 5, rows, None, path, ticks):
                        self.assertNotIn(dg.END, u)
                        rows.append(dict(user=u, answer="好"))
                    self.assertEqual(call.call_count, min(end - 1, 15))
            dg.sim.save(p / "key.json", key)
            dg.coverage(cfg, p)
            a, b = json.loads((p / "coverage.json").read_text())
            self.assertEqual([a["stop"], b["stop"]], ["natural", "limit"])
            self.assertEqual([e["issued"] for e in a["events"]], [True, True, False])
            self.assertEqual(
                [e["user_spoke"] for e in a["events"]], [True, False, False]
            )
            self.assertTrue(
                all(
                    e["issued"] and e["user_spoke"] and e["observed_turn"] is None
                    for e in b["events"]
                )
            )
            self.assertNotIn("arm", b)

    async def test_validation_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)
            cfg = dg.plan(dg.tasks("validation"), dg.host.ARMS)
            for name, case in cfg["tasks"].items():
                turns = cfg["main_turns"][name]
                ticks = cfg["action_turns"][name]
                for arm in cfg["arms"]:
                    rows = []
                    path = p / name / (arm + ".user.json")

                    def reply(client, text):
                        self.assertNotIn(dg.host.GUIDE, text)
                        self.assertNotIn(dg.host.ACTIVATE, text)
                        self.assertNotIn(case["check"], text)
                        return "新发言", 0.1

                    with patch.object(dg.sim, "request", side_effect=reply) as call:
                        async for u in dg.dialogue(
                            case, turns, rows, None, path, ticks
                        ):
                            wire = dg.host.message(arm, len(rows) + 1, u)
                            self.assertEqual(
                                dg.host.GUIDE in wire, arm == "prompt" and not rows
                            )
                            self.assertNotIn(case["motivation"], wire)
                            rows.append(dict(user=u, answer="上一条回答", wire=wire))
                        self.assertEqual(call.call_count, 15)
                    self.assertEqual(
                        json.loads(path.read_text())["action_turns"], ticks
                    )
                    self.assertEqual(len(rows), 16)
