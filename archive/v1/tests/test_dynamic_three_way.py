"""Offline contract checks for the two-stage user and the three CLI arms."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from eval import dynamic_three_way as dg
from eval.reports.portfolio_two_stage import pilot


class DynamicThreeWay(unittest.IsolatedAsyncioTestCase):
    def test_configuration(self):
        data = dg.tasks()
        self.assertEqual(len(data), 10)
        self.assertEqual(dg.PER_TASK, 109)
        self.assertEqual(data["portfolio"]["motivation"], pilot.COMMON)
        for field in ("opening", "persona"):
            self.assertEqual(data["retention"][field], data["retention_update"][field])
        config = dg.plan(data)
        self.assertEqual(
            config["main_turns"]["retention"], config["main_turns"]["retention_update"]
        )
        self.assertTrue(all(3 <= n <= 5 for n in config["main_turns"].values()))
        self.assertEqual(config["guide_injection"], "first_user_message")
        self.assertEqual(config["main"], "gemini-helium-low")
        self.assertEqual(config["user"], "gemini-helium-medium")
        self.assertEqual(config["judge"], config["user"])

    async def test_full_matrix_offline(self):
        n_streams = 0
        with TemporaryDirectory() as tmp:
            for case in dg.tasks().values():
                for turns in (3, 4, 5):
                    for arm in dg.host.ARMS:
                        with self.subTest(task=case["id"], turns=turns, arm=arm):
                            rows = []
                            path = Path(tmp) / "state.json"

                            def answer(client, text):
                                self.assertEqual(client, arm)
                                self.assertNotIn(case["check"], text)
                                self.assertNotIn("private-audit", text)
                                self.assertNotIn(dg.host.ACTIVATE, text)
                                self.assertNotIn(dg.host.GUIDE, text)
                                d = json.loads(text[len(dg.ROLE) :])
                                self.assertEqual(d["persona"], case["persona"])
                                self.assertEqual(len(d["history"]), len(rows) * 2)
                                self.assertEqual(
                                    d["history"][-1]["content"], f"{arm}-{len(rows)}"
                                )
                                if len(rows) < turns:
                                    self.assertNotIn("motivation", d)
                                    self.assertEqual(d["intent"], dg.FOCUS)
                                else:
                                    self.assertEqual(
                                        d["motivation"], case["motivation"]
                                    )
                                    self.assertEqual(d["intent"], dg.FREE)
                                return f"follow {len(rows)}", 0.2

                            with patch.object(
                                dg.sim, "request", side_effect=answer
                            ) as mock:
                                async for msg in dg.dialogue(
                                    case, turns, rows, arm, path
                                ):
                                    n = len(rows) + 1
                                    wire = dg.host.message(arm, n, msg)
                                    self.assertNotIn(case["check"], wire)
                                    self.assertNotIn(case["motivation"], wire)
                                    self.assertEqual(
                                        msg,
                                        case["opening"]
                                        if n == 1
                                        else f"follow {n - 1}",
                                    )
                                    rows.append(
                                        dict(
                                            user=msg,
                                            wire=wire,
                                            answer=f"{arm}-{n}",
                                            audit="private-audit",
                                        )
                                    )
                                self.assertEqual(mock.call_count, 15)
                            self.assertEqual(len(rows), 16)
                            self.assertEqual(
                                json.loads(path.read_text())["stop"], "limit"
                            )
                            n_streams += 1
        self.assertEqual(n_streams, 90)

    async def test_end_never_sent_to_host(self):
        with TemporaryDirectory() as tmp:
            for last in (2, 7, 15):
                path = Path(tmp) / "state.json"
                rows = []
                with patch.object(
                    dg.sim,
                    "request",
                    side_effect=[("继续", 1)] * (last - 1) + [(dg.END, 1)],
                ):
                    async for msg in dg.dialogue(
                        dg.tasks()["portfolio"], 4, rows, None, path
                    ):
                        self.assertNotEqual(msg, dg.END)
                        rows.append(dict(user=msg, answer="OK"))
                self.assertEqual(len(rows), last)
                self.assertEqual(json.loads(path.read_text())["stop"], "natural")

    async def test_fixed_replay_unchanged(self):
        with patch.object(dg.host.asyncio, "sleep") as delay:
            old = ["a", "b", "c", "d"]
            self.assertEqual(
                [s async for s in dg.host.scheduled_users(old, dg.host.delay)], old
            )
            self.assertEqual([c.args[0] for c in delay.await_args_list], [0, 8, 8, 36])

    async def test_offline_cli_roundtrip(self):
        import os
        import sys
        from unittest.mock import AsyncMock

        stub = """
import json, sys
from uuid import uuid4
sid=str(uuid4())
print(json.dumps(dict(event='init', init=dict(model='gemini-helium-low'), conversation_id=sid)))
for n, line in enumerate(sys.stdin, 1):
    assert json.loads(line)['message']['role']=='user'
    step=dict(step_type='user_input', step_index=n, conversation_id=sid)
    print(json.dumps(dict(event='step_update', step_update=step)))
    result=dict(conversation_id=sid,status='SUCCESS',response='public '+str(n))
    print(json.dumps(dict(event='result',result=result)),flush=True)
"""

        def configure(root, arm):
            (root / "work").mkdir()
            return [sys.executable, "-B", "-u", "-c", stub], os.environ.copy()

        async def collect(store, sid, rows, root):
            for row in rows:
                row["audit"] = {"result": "mock-private"}
            return []

        case = dg.tasks()["portfolio"]
        with (
            TemporaryDirectory() as tmp,
            patch.object(dg, "connect", return_value=object()),
            patch.object(dg.host, "installed_setup", configure),
            patch.object(dg.host, "collect", AsyncMock(side_effect=collect)),
        ):
            folder = Path(tmp)
            for arm in dg.host.ARMS:
                with patch.object(
                    dg.sim, "request", side_effect=[("next", 1)] * 3 + [(dg.END, 1)]
                ):
                    self.assertTrue(await dg.run_one(folder, "portfolio", arm, case, 3))
                saved = json.loads((folder / "portfolio" / (arm + ".json")).read_text())
                self.assertEqual(
                    [r["answer"] for r in saved["rows"]],
                    ["public 1", "public 2", "public 3", "public 4"],
                )
                self.assertEqual(
                    [r["n"] for r in saved["rows"] if dg.host.GUIDE in r["wire"]],
                    [1] if arm == "prompt" else [],
                )
                for r in saved["rows"]:
                    if r["n"] > 1:
                        self.assertEqual(r["wire"], r["user"])
                    self.assertEqual(r["wire"], dg.host.message(arm, r["n"], r["user"]))
                self.assertEqual("revisions" in saved, arm == "guard")
            dg.host.blind({"portfolio": case}, folder)
            raw = (folder / "review.json").read_text()
            self.assertEqual(len(json.loads(raw)), 3)
            for private in [
                dg.host.GUIDE[:12],
                dg.host.ACTIVATE,
                "mock-private",
                case["motivation"],
            ]:
                self.assertNotIn(private, raw)
