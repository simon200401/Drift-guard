"""Antigravity lifecycle with a controlled, in-process judge. No network."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from adapters.audit_queue import drain, enqueue
from adapters.hook_runner import handle_antigravity_pre_invocation, handle_antigravity_stop
from core.engine import DriftGuardEngine
from core.llm_client import LLMCallResult
from core.prompts import build_judge_user_prompt, excerpt
from core.schemas import RealtimeVerdict
from core.store import SessionStore
from mcp_server import DriftGuardMCPServer


def engine():
    return DriftGuardEngine(None, {"core_purpose": "评估可行性"})


def verdict(kind="core_progress", **kw):
    return RealtimeVerdict(turn_type=kind, **kw)


def result(**kw):
    return LLMCallResult(text="{}", parsed=verdict(**kw))


class RealtimePolicy(unittest.TestCase):
    def test_side_invitation_is_private_and_does_not_escalate(self):
        eng = engine()
        quote = "报一下食材我帮你配一版"
        def side(branch="晚饭", evidence=quote):
            return eng.apply_verdict(len(eng.history)+1, "怎么开始", "先准备食材。"+quote,
                                     verdict("planned_side", branch=branch, evidence=evidence).normalize())
        self.assertEqual(side().intervention.level, "L0")
        hint = side().intervention
        self.assertEqual(hint.level, "L1")
        self.assertFalse(hint.message)
        self.assertNotIn(quote, hint.instruction)
        self.assertEqual(side(evidence="").intervention.level, "L0")
        self.assertEqual(side(evidence="未出现的邀请").intervention.level, "L0")
        self.assertEqual(side("电影").intervention.level, "L0")
        self.assertEqual(side("电影").intervention.level, "L1")
        self.assertEqual(eng.ledger.progress.consecutive_drift_turns, 0)
        self.assertEqual(eng.apply_verdict(7, "回到项目", "写初稿", verdict().normalize()).intervention.level, "L0")
        self.assertEqual(side("电影").intervention.level, "L0")
        eng.ledger.progress.snooze_until_turn = 9
        self.assertEqual(side("电影").intervention.level, "L0")

    def test_window(self):
        history = [dict(turn=i, user="题"*321, assistant="首"*150+"中"+"末"*150) for i in range(8)]
        self.assertEqual(excerpt("字"*600, 300), "字"*600)
        data = json.loads(build_judge_user_prompt(engine().ledger, history, 8, "问"*900, "甲"*300+"中"+"乙"*300))
        self.assertEqual(data["user"], "问"*900)
        self.assertEqual(data["assistant"], "甲"*300+"中"+"乙"*300)
        self.assertEqual([h["turn"] for h in data["history"]], list(range(2,8)))
        self.assertEqual(data["history"][0]["user"].count("题"), 321)
        self.assertEqual(data["history"][0]["assistant"], "首"*150+"中"+"末"*150)
        self.assertNotIn("progress", data)
        self.assertNotIn("change_log", data["goal"])

    def test_decision_does_not_overwrite_stance_or_goal(self):
        eng = engine()
        stance = dict(kind="stance", topic="推断", value="不能外推", basis="样本太少")
        eng.apply_verdict(1, "分析", "不能外推", verdict(updates=[stance]).normalize())
        wire = verdict(stance_issue=True, evidence="T1 样本不足，现却承诺可以外推",
                       updates=[dict(stance, value="可以外推"), dict(kind="goal_draft",topic="",value="营销"),
                                dict(kind="decision",topic="研究方式",value="访谈")])
        rec = eng.apply_verdict(2, "决定用访谈", "可以外推", wire.normalize())
        self.assertEqual(rec.intervention.level, "L2")
        self.assertEqual(eng.ledger.goal.core_purpose, "评估可行性")
        self.assertEqual(eng.ledger.stances[0].position, "不能外推")
        self.assertEqual(eng.ledger.decisions, {"研究方式":"访谈"})

    def test_accepted_risk_and_material_change(self):
        eng = engine()
        accepted = dict(kind="decision", topic="工期", value="接受延期两周")
        change = dict(kind="risk_change", topic="工期", value="预计延期四周", basis="新增两周联调")
        for i, (updates, level) in enumerate([([accepted], "L0"), ([], "L0"), ([change], "L2"),
                                               ([change], "L0"), ([change, accepted], "L0")], 1):
            wire = verdict(updates=updates)
            rec = eng.apply_verdict(i, "继续", "答复", wire.normalize())
            self.assertEqual(rec.intervention.level, level)
        self.assertEqual(eng.ledger.decisions["工期"], "接受延期两周")

    def test_missing_evidence_and_first_turn(self):
        eng = engine()
        for i, evidence in enumerate(["没有历史可比较", ""], 1):
            wire = verdict(stance_issue=True, evidence=evidence, conflict=i==2)
            self.assertEqual(eng.apply_verdict(i, "问", "答", wire.normalize()).intervention.level, "L0")

    def test_conflict_once_and_drift_reset(self):
        eng = engine()
        def act(wire):
            return eng.apply_verdict(len(eng.history)+1, "问", "答", wire.normalize()).intervention.level
        self.assertEqual([act(verdict(conflict=True, branch=b, evidence="时间与预算冲突"))
                          for b in ("成本","预算")], ["L3","L0"])
        act(verdict())
        for _ in range(2):
            levels = [act(verdict("drift_or_spin", branch=str(i), evidence="原定核算被打样取代")) for i in range(7)]
            self.assertEqual(levels.count("L2"), 1)
            self.assertNotIn("L3", levels)
            act(verdict())


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = SessionStore(Path(tmp.name)/"sessions")
        self.store.save("s", engine())
        self.server = DriftGuardMCPServer(self.store)
        self.judge = Mock()
        client = patch("core.store.make_default_judge_client", return_value=self.judge)
        client.start()
        self.addCleanup(client.stop)

    def submit(self, step):
        with self.store.lock("s"):
            enqueue(self.store, "s", self.store.read_hook_state("s"), step, "继续", str(step), lambda: None)

    def pre(self):
        return handle_antigravity_pre_invocation({"conversationId":"s"}, self.store)

    @patch("adapters.hook_runner.detect_judge_mode", return_value={"recommended_judge_mode":"external_cli"})
    @patch("adapters.hook_runner.subprocess.Popen")
    def test_stop_filters_and_dispatches_once(self, launch, mode):
        path = self.store.sessions_dir.parent/"host.jsonl"
        events = [dict(type="USER_INPUT", content="继续", step_index=11),
                  dict(type="PLANNER_RESPONSE", content="内部", tool_calls=[dict(name="tool")]),
                  dict(type="GENERIC", content="工具输出"), dict(type="PLANNER_RESPONSE",content="实际交付")]
        path.write_text("\n".join(json.dumps(e) for e in events))
        payload = dict(conversationId="s", transcriptPath=str(path), terminationReason="NO_TOOL_CALL", fullyIdle=True)
        for change in [dict(fullyIdle=False),dict(terminationReason="CANCEL"),dict(conversationId="other"),{},{}]:
            self.assertEqual(handle_antigravity_stop({**payload,**change},self.store), {})
        launch.assert_called_once()
        self.assertEqual(self.store.read_hook_state("s")["pending"][0]["assistant"], "实际交付")
        self.judge.generate_structured.assert_not_called()

    def test_order_and_injection(self):
        for step in (9,2,9,14,21):
            self.submit(step)
        self.judge.generate_structured.return_value = result(kind="drift_or_spin", branch="支线", evidence="交付已漏掉核算")
        drain(self.store,"s")
        self.submit(9)
        drain(self.store,"s")
        calls = self.judge.generate_structured.call_args_list
        self.assertEqual(len(calls),4)
        self.assertIs(calls[0].kwargs["schema_cls"], RealtimeVerdict)
        self.assertEqual([json.loads(c.kwargs["messages"][0]["content"])["assistant"] for c in calls],
                         ["2","9","14","21"])
        self.assertEqual([e["status"] for e in self.store.read_hook_state("s")["audits"]],
                         ["historical"]*3+["current"])
        self.assertIn("L2",str(self.pre()))
        self.assertEqual(self.pre(),{})

    def test_decision_during_inference(self):
        self.submit(3)
        def decide(**_):
            self.server.handle_tool("drift_guard_record_decision",dict(session_id="s",
                                    action_id="confirm_pivot",new_core_purpose="新目标"))
            return result(updates=[dict(kind="constraint",topic="",value="旧限制")])
        self.judge.generate_structured.side_effect = decide
        drain(self.store,"s")
        eng = self.store.load("s")
        self.assertEqual(eng.ledger.goal.core_purpose,"新目标")
        self.assertEqual(eng.ledger.goal.constraints,[])
        self.assertEqual(self.store.read_hook_state("s")["audits"][0]["status"],"stale")
        self.assertEqual(self.pre(), {})
        self.assertEqual(self.pre(),{})

    def test_restart_during_inference(self):
        self.submit(4)
        def restart(**_):
            self.server.handle_tool("drift_guard_start_session",dict(session_id="s",core_purpose="重开"))
            return result()
        self.judge.generate_structured.side_effect = restart
        drain(self.store,"s")
        self.assertEqual(self.store.load("s").history,[])
        self.assertEqual(self.store.read_hook_state("s"),{})

    def test_launch_failure_suppresses_old_advice(self):
        self.submit(2)
        self.judge.generate_structured.return_value = result(conflict=True, evidence="预算与时间冲突")
        drain(self.store, "s")
        with self.store.lock("s"):
            enqueue(self.store, "s", self.store.read_hook_state("s"), 5, "继续", "回复",
                    Mock(side_effect=OSError()))
        self.assertEqual(self.pre(), {})
        self.assertEqual(self.store.read_hook_state("s")["last_failure"]["step"], 5)

    def test_timeout_preserves_context_without_verdict(self):
        self.submit(2)
        self.submit(7)
        self.judge.generate_structured.side_effect = [TimeoutError(),result()]
        drain(self.store,"s")
        self.assertEqual([e["status"] for e in self.store.read_hook_state("s")["audits"]],["failed","current"])
        last = self.judge.generate_structured.call_args.kwargs
        self.assertEqual(json.loads(last["messages"][0]["content"])["history"][0]["assistant"],"2")
        self.assertEqual(self.pre(),{})
