"""Queue/restart regression tests use mock transports and temporary stores only."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from eval.acp_queue_probe import SID, TURNS, TrialJudge, TrialStore, batch


def reply(*changes):
    return json.dumps(dict(stance_issue=None, goal_issue=None, updates=changes))


class QueueProbeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.judge = TrialJudge(root)
        self.store = TrialStore(root, self.judge)
        self.store.save(SID, self.store.load(SID))
        self.old = Mock()
        self.old.new_session.return_value = "first"
        self.judge.client = self.old
        self.new = Mock()
        self.new.new_session.side_effect = ["retry", "next"]
        self.judge.start = Mock(side_effect=lambda: setattr(self.judge, "client", self.new))

    def test_restart_once_same_input_single_commit(self):
        self.old.prompt.side_effect = RuntimeError("ACP process ended")
        self.old.proc.poll.return_value = -9
        self.old.interrupted = True
        change = dict(op="ADD", target_id="", kind="stance", topic="访谈",
                      value="不能推断全量比例", basis="人数少", evidence="一对一访谈人数较少")
        self.new.prompt.side_effect = [reply(change), reply()]
        engine = batch(self.store, [1, 2], gap=0)
        self.judge.start.assert_called_once()
        self.assertEqual(self.old.prompt.call_args.args[1], self.new.prompt.call_args_list[0].args[1])
        self.assertEqual([c["attempts"] for c in self.judge.calls], [2, 1])
        self.assertEqual(self.judge.calls[1]["history"], [1])
        self.assertEqual(self.judge.calls[1]["memory_count"], 1)
        self.assertEqual(len(engine.memory_log), 1)
        self.assertEqual([h["user"] for h in engine.history], [r[0] for r in TURNS[:2]])

    def test_no_retry_on_live_session_mismatch(self):
        self.old.proc.poll.return_value = None
        self.old.prompt.side_effect = RuntimeError("Unexpected session ID")
        with self.assertRaisesRegex(RuntimeError, "Queue verification failed"):
            batch(self.store, [1])
        self.judge.start.assert_not_called()
        self.assertEqual(self.store.read_hook_state(SID)["audits"][0]["status"], "failed")

    def test_second_crash_is_not_silent_or_retried(self):
        for proc in (self.old, self.new):
            proc.proc.poll.return_value = -9
            proc.prompt.side_effect = RuntimeError("ACP process ended")
        with self.assertRaisesRegex(RuntimeError, "Queue verification failed"):
            batch(self.store, [1])
        self.judge.start.assert_called_once()
        self.assertEqual(self.judge.calls[0]["attempts"], 2)
        self.assertFalse(self.store.load(SID).memory_log)

    def test_rejected_source_does_not_reach_store(self):
        self.old.prompt.return_value = reply(dict(op="ADD", target_id="", kind="requirement",
            topic="选型", value="选表单", basis="", evidence="我决定只做表单"))
        engine = batch(self.store, [1])
        self.assertEqual(self.judge.calls[0]["unmatched"], [0])
        self.assertFalse(engine.memory_log)

    def test_saved_verdicts_reproduce_ledger_without_crash(self):
        # Characterize the existing bridge, not the desired long-term memory behavior.
        report = Path(__file__).resolve().parents[1] / "eval/reports/neon_compact_pilot/queue_records.json"
        saved = json.loads(report.read_text(encoding="utf-8"))
        engine = self.store.load(SID)
        engine.ledger.goal.core_purpose = "选定内测反馈的收集方式"
        engine.ledger.goal.status = "locked"
        self.store.save(SID, engine)
        self.old.new_session.side_effect = list("abcdef")
        self.old.prompt.side_effect = [json.dumps(c["verdict"]) for c in saved["calls"]]
        engine = batch(self.store, [1, 2, 3, 4, 5, 6], gap=0)
        self.judge.start.assert_not_called()
        self.assertEqual(engine.memory_log, saved["memory_log"])
        self.assertEqual(engine.memory_rejections, saved["rejected"])
