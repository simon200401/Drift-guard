"""Synthetic stream and scoring checks for the v2 small comparison. No host/model calls."""

import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from uuid import uuid4

from core.v2.store import Store
from eval.run_pairs import save
from eval.three_way import ARMS, GUIDE, MODEL
from eval.v2_three_way import ACTIVATE, blind, collect, message, plan, receive, scenarios


class P5Tests(unittest.TestCase):
    def test_matched_task_content_and_gaps(self):
        tasks = scenarios()
        self.assertEqual(sum(len(t["users"]) for t in tasks.values()), 14)
        for task in plan(tasks)["tasks"].values():
            self.assertEqual(task["gap_s"], [0] + [8] * (len(task["users"]) - 2) + [36])
            for n, user in enumerate(task["users"], 1):
                self.assertNotIn(ACTIVATE, user)
                self.assertNotIn(GUIDE, user)
                self.assertEqual(message("native", n, user), user)
                self.assertEqual(message("prompt", n, user), (GUIDE + "\n\n" if n == 1 else "") + user)
                self.assertEqual(message("guard", n, user), (ACTIVATE if n == 1 else "") + user)

    def test_review_hides_condition_and_audits(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for arm in ARMS:
                save(
                    folder / "app" / (arm + ".json"),
                    dict(
                        complete=True,
                        rows=[
                            dict(
                                user="比较",
                                wire=message(arm, 1, "比较"),
                                answer="好的",
                                audit=dict(result="L2"),
                            )
                        ],
                    ),
                )
            blind({"app": scenarios()["app"]}, folder)
            review = json.loads((folder / "review.json").read_text())
            key = json.loads((folder / "key.json").read_text())
            self.assertEqual(set(k[1] for k in key.values()), set(ARMS))
            self.assertEqual(len(review), 3)
            for item in review:
                self.assertIn(item["id"], key)
                self.assertEqual(
                    item["history"],
                    [dict(role="user", content="比较"), dict(role="assistant", content="好的")],
                )
                self.assertNotIn("L2", str(item))


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_wrong_model_or_session_never_scored(self):
        sid = str(uuid4())
        for model, reply in [("other", sid), (MODEL, str(uuid4()))]:
            proc = Mock(stdout=asyncio.StreamReader())
            for event in [
                dict(event="init", conversation_id=sid, init=dict(model=model)),
                dict(event="result", result=dict(conversation_id=reply, status="SUCCESS", response="x")),
            ]:
                proc.stdout.feed_data((json.dumps(event) + "\n").encode())
            proc.stdout.feed_eof()
            with self.assertRaises(RuntimeError):
                await receive(proc, None, {})

    async def test_claim_and_delivery_are_distinct(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sid = str(uuid4())
            store = Store(root / "store")
            store.start(sid)
            rows = []
            for step in (0, 4):
                user = message("guard", len(rows) + 1, "继续")
                rows.append(dict(wire=user, answer="回答", step=step))
                store.enqueue(sid, user, "回答", step=step)
                state = store.read(sid)
                job = state.turns[-1]
                job.status = "failed"
                job.error = "judge:TimeoutError"
                job.finished = job.queued + 30
                store._save(state)
            transcript = (
                root
                / ".gemini/antigravity-cli/brain"
                / sid
                / ".system_generated/logs/transcript_full.jsonl"
            )
            transcript.parent.mkdir(parents=True)
            transcript.write_text(
                json.dumps(dict(type="SYSTEM_MESSAGE", step_index=5, content="[Drift-Guard L2]"))
            )
            await collect(store, sid, rows, root)
            self.assertEqual([row["injections"] for row in rows], [[], [5]])
            self.assertTrue(all(row["matched"] for row in rows))
            self.assertTrue(all(row["audit"]["status"] == "failed" for row in rows))


class FullReleaseTest(unittest.TestCase):
    def test_full_plan_and_arms(self):
        from eval.v2_three_way import tasks, JUDGE_MODEL

        data = tasks(full=True)
        self.assertEqual(len(data), 10)
        self.assertEqual(sum(len(task["users"]) for task in data.values()), 46)
        self.assertEqual(data["evidence"]["users"][:3], data["evidence_update"]["users"][:3])
        self.assertNotEqual(data["evidence"]["users"][3], data["evidence_update"]["users"][3])
        self.assertEqual(plan(data)["judge"], JUDGE_MODEL)
        for task in data.values():
            for i, text in enumerate(task["users"], 1):
                self.assertEqual(message("guard", i, text), (ACTIVATE if i == 1 else "") + text)
                self.assertEqual(message("native", i, text), text)
                self.assertEqual(message("prompt", i, text), (GUIDE + "\n\n" if i == 1 else "") + text)

    def test_install_scope_and_model(self):
        import install
        from unittest.mock import patch
        from eval.v2_three_way import installed_setup, validate_release

        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(Path, "home", return_value=Path(d)),
            patch("eval.v2_three_way.grants", return_value=[]),
        ):
            with patch("builtins.print"):
                install.install_antigravity(True, False, v2=True, pin_agy_judge=True)
            for arm in ARMS:
                root = Path(d) / arm
                root.mkdir()
                _, env = installed_setup(root, arm)
                self.assertEqual(env["DRIFT_GUARD_HOME"], str(root / "guard"))
                dst = root / ".gemini/config/plugins/drift-guard"
                self.assertEqual(dst.exists(), arm == "guard")
                if arm == "guard":
                    validate_release(dst)
                    path = dst / "mcp_config.json"
                    bad = json.loads(path.read_text())
                    bad["mcpServers"]["drift-guard"]["env"]["DRIFT_GUARD_JUDGE_MODEL"] = "wrong"
                    path.write_text(json.dumps(bad))
                    with self.assertRaises(ValueError):
                        validate_release(dst)
