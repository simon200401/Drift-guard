"""Bounded wait and ACP preparation checks. No network, real clock or installed plugin."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from adapters.hook_runner import _v2_wait_seconds, handle_v2_pre_invocation
from core.acp import ACPJudge
from core.llm_client import LLMConfig
from core.v2.schemas import Verdict
from core.v2.store import Store

ALERT = dict(stance_issue=dict(notify=True, reason="无据改判"), goal_issue=None, updates=[])
OK = dict(stance_issue=None, goal_issue=None, updates=[])


class WaitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name))
        self.sid = "synthetic"
        self.store.start(self.sid)
        self.gen = self.store.read(self.sid).generation
        self.t = 0
        self.after_tick = None

    def enqueue(self, step=0):
        return self.store.enqueue(self.sid, "继续", "建议", step=step)

    def sleep(self, dt):
        self.t += dt
        cb, self.after_tick = self.after_tick, None
        if cb:
            cb()

    def wait(self, seconds=10):
        return self.store.before_reply(self.sid, self.t + seconds, clock=lambda: self.t, sleep=self.sleep)

    def finish(self, result=ALERT, status="current"):
        # Take the state lock during the Hook's sleep, just like a real worker.
        with self.store.lock(self.sid):
            state = self.store.read(self.sid)
            job = state.turns[-1]
            job.status = status
            job.finished = 10
            if status == "current":
                job.verdict = Verdict.model_validate(result)
                job.level = "L2" if result == ALERT else "L0"
            self.store._save(state)

    def test_budget_parser_and_host_deadline(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(_v2_wait_seconds(), 14)
            for value, want in [
                ("10", 10),
                ("11.5", 11.5),
                ("30", 15),
                ("-1", 0),
                ("0", 0),
                ("nan", 0),
                ("inf", 0),
                ("bad", 0),
            ]:
                os.environ["DRIFT_GUARD_WAIT_SECONDS"] = value
                self.assertEqual(_v2_wait_seconds(), want)
            os.environ["DRIFT_GUARD_WAIT_SECONDS"] = "15"
            store = Mock()
            store.before_reply.return_value = None
            self.assertEqual(handle_v2_pre_invocation(dict(conversationId="s"), store, started=20), {})
            store.before_reply.assert_called_once_with("s", 34.5)

    def test_tool_callback_only_consumes_ready_advice(self):
        payload = dict(conversationId=self.sid, invocationNum=1)
        self.enqueue()
        with self.store.worker_lock(self.sid, self.gen):
            with patch("core.v2.store.Store._has_worker", side_effect=AssertionError("unexpected wait")):
                self.assertEqual(handle_v2_pre_invocation(payload, self.store), {})
            self.finish()
            self.assertIn("injectSteps", handle_v2_pre_invocation(payload, self.store))
            self.assertEqual(handle_v2_pre_invocation(payload, self.store), {})

    def test_no_wait_on_empty_missing_worker_disabled_or_manual(self):
        self.assertIsNone(self.wait())
        self.enqueue()
        self.assertIsNone(self.wait())
        with self.store.worker_lock(self.sid, self.gen):
            self.assertIsNone(self.wait(0))
            self.enqueue(step=None)
            self.assertIsNone(self.wait())
            self.store.close(self.sid, self.store.read(self.sid).snapshot)
            self.assertIsNone(self.wait())
        self.assertEqual(self.t, 0)

    def test_wake_on_advice_and_claim_only_once(self):
        self.enqueue()
        with self.store.worker_lock(self.sid, self.gen):
            self.after_tick = self.finish
            self.assertEqual(self.wait().level, "L2")
            self.assertIsNone(self.wait())
        self.assertAlmostEqual(self.t, 0.1)
        self.assertEqual(self.store.read(self.sid).turns[-1].receipt.channel, "hook")

    def collide_with_publish(self, release):
        # The worker has renamed the new snapshot, but still owns the state lock.
        owner = self.store.lock(self.sid)
        owner.__enter__()
        self.addCleanup(owner.__exit__, None, None, None)
        state = self.store.read(self.sid)
        job = state.turns[-1]
        job.status, job.level, job.finished = "current", "L2", 10
        job.verdict = Verdict.model_validate(ALERT)
        self.store._save(state)
        if release:
            self.after_tick = lambda: owner.__exit__(None, None, None)

    def test_short_publish_collision_keeps_current_advice(self):
        self.enqueue()
        with self.store.worker_lock(self.sid, self.gen):
            self.after_tick = lambda: self.collide_with_publish(True)
            plan = self.wait()
            self.assertIsNotNone(plan)
            self.assertEqual(plan.level, "L2")
            self.assertIsNone(self.wait(0))
        self.assertLessEqual(self.t, 0.14)

    def test_first_check_arrives_just_after_publish(self):
        self.enqueue()
        self.collide_with_publish(True)
        # A later tool callback must never wait, even for an already visible L2.
        self.assertIsNone(self.wait(0))
        self.assertEqual(self.t, 0)
        plan = self.wait()
        self.assertIsNotNone(plan)
        self.assertEqual(plan.level, "L2")
        self.assertAlmostEqual(self.t, 0.01)
        self.assertIsNone(self.wait(0))

    def test_first_check_does_not_claim_replacement(self):
        self.enqueue()
        self.collide_with_publish(True)
        unlock = self.after_tick

        def replace():
            unlock()
            self.enqueue(1)
            self.finish()

        self.after_tick = replace
        self.assertIsNone(self.wait())
        self.assertAlmostEqual(self.t, 0.01)
        self.assertEqual(self.wait(0).level, "L2")

    def test_first_check_cannot_repeat_mcp_claim(self):
        self.enqueue()
        self.collide_with_publish(True)
        unlock = self.after_tick

        def take():
            unlock()
            self.store.consume(self.sid, channel="mcp", snapshot=self.store.read(self.sid).snapshot)

        self.after_tick = take
        self.assertIsNone(self.wait())
        self.assertEqual(self.store.read(self.sid).turns[-1].receipt.channel, "mcp")

    def test_first_check_stops_at_short_deadline(self):
        self.enqueue()
        self.collide_with_publish(False)
        self.assertIsNone(self.wait(0.014))
        self.assertAlmostEqual(self.t, 0.014)
        self.assertIsNone(self.store.read(self.sid).turns[-1].receipt)

    def test_first_check_drops_recreated_same_number(self):
        self.enqueue()
        self.collide_with_publish(True)
        unlock = self.after_tick

        def reset():
            unlock()
            self.store.start(self.sid, reset=True)
            self.enqueue()
            self.finish()

        self.after_tick = reset
        self.assertIsNone(self.wait())
        self.assertEqual(self.store.read(self.sid).turns[-1].turn, 1)
        self.assertEqual(self.wait(0).level, "L2")

    def test_first_check_contention_without_an_alert_is_immediate(self):
        self.enqueue()
        self.finish(OK)
        with self.store.lock(self.sid):
            self.assertIsNone(self.wait())
        self.assertEqual(self.t, 0)

    def test_persistent_publish_collision_is_bounded(self):
        self.enqueue()
        with self.store.worker_lock(self.sid, self.gen):
            self.after_tick = lambda: self.collide_with_publish(False)
            self.assertIsNone(self.wait())
        self.assertGreater(self.t, 0.1)
        self.assertLessEqual(self.t, 0.14)
        self.assertIsNone(self.store.read(self.sid).turns[-1].receipt)

    def test_collision_does_not_extend_budget(self):
        self.enqueue()
        with self.store.worker_lock(self.sid, self.gen):
            self.after_tick = lambda: self.collide_with_publish(False)
            self.assertIsNone(self.wait(0.105))
        self.assertAlmostEqual(self.t, 0.105)

    def test_new_callback_during_wait_does_not_block_or_steal(self):
        self.enqueue()
        snap = self.store.read(self.sid).snapshot

        def callback():
            another = Store(self.store.files.sessions_dir.parent.parent)
            self.assertIsNone(another.before_reply(self.sid, 20, clock=lambda: self.t, sleep=self.sleep))
            self.assertEqual(self.store.read(self.sid).snapshot, snap)
            self.finish()

        self.after_tick = callback
        with self.store.worker_lock(self.sid, self.gen):
            self.assertEqual(self.wait().level, "L2")
        self.assertAlmostEqual(self.t, 0.1)

    def test_timeout_once_per_step_late_result_available_without_wait(self):
        self.enqueue()
        with self.store.worker_lock(self.sid, self.gen):
            self.assertIsNone(self.wait())
            self.assertAlmostEqual(self.t, 10)
            self.assertIsNone(self.wait())
            self.assertAlmostEqual(self.t, 10)
            self.assertEqual(self.store.read(self.sid).turns[-1].status, "pending")
            self.finish()
            self.assertEqual(self.wait(0).level, "L2")
            self.enqueue(4)
            self.assertIsNone(self.wait(3))
            self.assertAlmostEqual(self.t, 13)

    def test_superseded_or_closed_during_wait(self):
        self.enqueue()
        with self.store.worker_lock(self.sid, self.gen):
            self.after_tick = lambda: self.enqueue(1)
            self.assertIsNone(self.wait())
            self.after_tick = lambda: self.store.close(self.sid, self.store.read(self.sid).snapshot)
            self.assertIsNone(self.wait())
            self.assertAlmostEqual(self.t, 0.2)

    def test_new_generation_cannot_be_consumed_by_old_hook(self):
        self.enqueue()

        def replace():
            row = self.store.start(self.sid, reset=True)
            self.store.apply(self.sid, row["snapshot"], "用户", "回答", ALERT)

        self.after_tick = replace
        with self.store.worker_lock(self.sid, self.gen):
            self.assertIsNone(self.wait())
        self.assertEqual(self.wait().level, "L2")
        self.assertAlmostEqual(self.t, 0.1)

    def test_failure_and_silence_release_early(self):
        with self.store.worker_lock(self.sid, self.gen):
            for step, status in enumerate(("failed", "current", "stale")):
                self.enqueue(step)
                self.after_tick = lambda: self.finish(OK, status)
                self.assertIsNone(self.wait())
        self.assertAlmostEqual(self.t, 0.3)

    def test_contended_lock_and_worker_exit(self):
        self.enqueue()
        with self.store.lock(self.sid):
            self.assertIsNone(self.wait())
        self.assertEqual(self.t, 0)
        owner = self.store.worker_lock(self.sid, self.gen)
        owner.__enter__()
        self.after_tick = lambda: owner.__exit__(None, None, None)
        self.assertIsNone(self.wait())
        self.assertAlmostEqual(self.t, 0.1)

    def test_starting_work_does_not_reset_budget(self):
        self.enqueue()
        with self.store.worker_lock(self.sid, self.gen):
            self.after_tick = lambda: self.finish(status="running")
            self.assertIsNone(self.wait(1.75))
        self.assertAlmostEqual(self.t, 1.75)


class PreparedSessionTests(unittest.TestCase):
    def setUp(self):
        self.client = ACPJudge(LLMConfig())
        self.addCleanup(self.client.close)
        self.client.compatible_cli = False
        self.conn = Mock()
        self.conn.proc.poll.return_value = None
        self.conn.new_session.side_effect = ["warm", "next", "third"]
        self.conn.prompt.return_value = json.dumps(OK)
        self.client.connection = self.conn

    def send(self):
        return self.client.generate_structured([{"role": "user", "content": "示例"}], Verdict)

    def test_empty_sessions_used_once_without_priming_prompts(self):
        self.client.prewarm()
        self.client.prewarm()
        self.conn.prompt.assert_not_called()
        self.send()
        self.client.prepare_next()
        self.client.prepare_next()
        self.assertEqual(self.conn.prompt.call_count, 1)
        self.send()
        self.send()
        self.assertEqual([c.args[0] for c in self.conn.prompt.call_args_list], ["warm", "next", "third"])
        self.assertEqual(self.conn.new_session.call_count, 3)

    def test_dead_warm_session_replaced_before_send(self):
        self.client.prewarm()
        self.conn.proc.poll.return_value = 1
        with patch("core.acp.Connection") as create:
            create.return_value.new_session.return_value = "replacement"
            create.return_value.prompt.return_value = json.dumps(OK)
            self.send()
            self.conn.prompt.assert_not_called()
            create.return_value.prompt.assert_called_once()

    def test_failed_prompt_never_prepares_on_closed_transport(self):
        self.client.prewarm()
        self.conn.prompt.side_effect = TimeoutError
        with self.assertRaises(TimeoutError):
            self.send()
        with patch("core.acp.Connection") as create:
            self.client.prepare_next()
            create.assert_not_called()
        self.assertIsNone(self.client.ready_sid)
        self.conn.prompt.assert_called_once()
