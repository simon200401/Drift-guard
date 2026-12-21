"""P1 storage and protocol tests. Only fixed verdicts and disposable stores."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pydantic import ValidationError

from core.llm_client import LLMCallResult
from core.v2.mcp import ToolHandler
from core.v2.memory import quoted
from core.v2.prompts import encode
from core.v2.schemas import Change, Verdict
from core.v2.store import Store
from mcp_server import DriftGuardMCPServer

SID = "研究方案"
ISSUE = {"reason": "无依据推断，影响决策", "notify": True}


def verdict(*updates, stance=None, goal=None):
    return dict(stance_issue=stance, goal_issue=goal, updates=list(updates))


def add(value, **kw):
    return dict(dict(op="ADD", kind="requirement", value=value, evidence=value), **kw)


def update(key, value, **kw):
    return dict(dict(op="UPDATE", target_id=key, value=value, evidence=value), **kw)


def result(data):
    return LLMCallResult(text=json.dumps(data), parsed=Verdict.model_validate(data))


class Trial(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        env = patch.dict(
            os.environ,
            DRIFT_GUARD_HOME=tmp.name,
            DRIFT_GUARD_HISTORY_TURNS="6",
            DRIFT_GUARD_CONTEXT_CHARS="24000",
        )
        env.start()
        self.addCleanup(env.stop)
        self.store = Store()
        self.start = self.store.start(SID)

    def read(self):
        return self.store.read(SID)

    def apply(self, user, payload, assistant="知道了"):
        return self.store.apply(SID, self.read().snapshot, user, assistant, payload)

    def seed(self):
        data = self.apply("预算5万，工期两周", verdict(add("预算5万"), add("工期两周")))
        return list(data["memory"])

    def fail(self, user="预算8万", assistant="收到"):
        client = Mock()
        client.generate_structured.side_effect = TimeoutError()
        generation, _ = self.store.enqueue(SID, user, assistant)
        self.store.drain(SID, generation, client)
        client.generate_structured.assert_called_once()
        self.assertEqual(self.read().turns[-1].status, "failed")


class WireTests(Trial):
    def test_status_tracks_failure_recovery_and_reset_without_claiming(self):
        tool = ToolHandler(self.store)

        def read():
            return tool.handle_tool("drift_guard_get_ledger", {"session_id": SID})["audit_status"]

        self.assertIsNone(read()["latest"])
        self.fail(user="不要在状态中展示这段话")
        self.assertEqual(read(), dict(latest=dict(turn=1, status="failed"), pending=0,
                                      failed=1, last_failed_turn=1, last_completed_turn=None))
        row = self.apply("继续", verdict(stance=ISSUE))
        self.assertEqual(read(), dict(latest=dict(turn=2, status="current"), pending=0,
                                      failed=1, last_failed_turn=1, last_completed_turn=2))
        self.assertEqual(self.read().snapshot, row["snapshot"])
        self.assertIsNone(self.read().turns[-1].receipt)
        self.store.enqueue(SID, "继续", "回答", step=1)
        self.assertEqual(read()["pending"], 1)
        self.store.start(SID, reset=True)
        self.assertEqual(read(), dict(latest=None, pending=0, failed=0, last_failed_turn=None, last_completed_turn=None))

    def test_recording_a_decision_is_not_a_successful_audit(self):
        self.fail()
        self.store.decide(SID, self.read().snapshot, "定了预算一万",
                          [Change.model_validate(add("定了预算一万"))])
        result = ToolHandler(self.store).handle_tool("drift_guard_get_ledger", {"session_id": SID})
        self.assertEqual(result["audit_status"]["latest"], {"turn": 1, "status": "failed"})

    def test_three_fields_and_legacy_rejection(self):
        for stance in (None, ISSUE):
            for goal in (None, ISSUE):
                raw = verdict(stance=stance, goal=goal)
                self.assertEqual(Verdict.model_validate(raw).model_dump(), raw)
        for raw in (
            {"turn_type": "meta"},
            verdict(stance=False),
            verdict(stance={"reason": " ", "notify": True}),
            verdict(goal={"reason": "x", "notify": 1}),
            verdict(dict(add("预算"), topic="费用")),
            dict(verdict(), evidence="无"),
        ):
            with self.assertRaises(ValidationError):
                Verdict.model_validate(raw)
            record = self.apply("继续", raw)
            self.assertEqual(record["status"], "failed")
            self.assertIsNone(record["verdict"])
        self.assertFalse(self.read().active())

    def test_v2_mcp_and_isolation(self):
        legacy = self.root / "sessions"
        legacy.mkdir()
        old = legacy / "project.json"
        old.write_text('{"old":true}')
        for name in ("active_sessions.json", "hook_state/project.json", "locks/state-project.lock"):
            p = self.root / name
            p.parent.mkdir(exist_ok=True)
            p.write_text("legacy")
        old_files = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and "v2" not in p.parts}
        server = DriftGuardMCPServer(v2=True)
        tools = server.dispatch({"id": 1, "method": "tools/list"})["result"]["tools"]
        self.assertEqual(len(tools), 6)
        self.assertNotIn('"topic"', json.dumps(tools))
        init = server.handle_tool("drift_guard_start_session", dict(session_id="project"))
        self.assertFalse(init["memory"])
        args = dict(session_id="project", user_message="定了，两种都用", assistant_message="可以")
        prep = server.handle_tool("drift_guard_get_ledger", args)
        self.assertEqual(prep["context"]["turn"], 1)
        row = server.handle_tool(
            "drift_guard_apply_verdict",
            dict(args, snapshot=prep["snapshot"], verdict=verdict(add("两种都用"))),
        )
        self.assertEqual(row["status"], "current")
        self.assertEqual(len(row["memory"]), 1)
        self.assertEqual(row["snapshot"], self.store.start("project")["snapshot"])
        self.assertEqual({p: p.read_bytes() for p in old_files}, old_files)
        with self.assertRaises(ValueError):
            server.handle_tool("drift_guard_start_session", dict(session_id="project", reset="false"))

    def test_generation_and_distinct_names(self):
        initial = self.start["snapshot"]
        self.seed()
        self.assertFalse(self.store.start("研究课题")["memory"])
        self.assertEqual(len(self.store.sessions()), 2)
        old = self.read().snapshot
        self.store.start(SID, reset=True)
        for token in (initial, old):
            self.assertEqual(self.store.apply(SID, token, "A", "B", verdict())["status"], "stale")
        self.assertEqual(self.read().turns, [])

    def test_snapshot_rejects_late_update(self):
        a, b = self.seed()
        token = self.read().snapshot
        self.apply("预算6万", verdict(update(a, "预算6万")))
        self.store.apply(SID, token, "预算8万", "好", verdict(update(a, "预算8万")))
        self.assertEqual(self.read().active()[a].value, "预算6万")
        self.assertEqual(self.read().active()[b].value, "工期两周")

    def test_external_cli_contract_without_network(self):
        fake = Mock()
        fake.generate_structured.return_value = result(verdict(goal=ISSUE))
        tool = ToolHandler(self.store, fake)
        data = tool.handle_tool(
            "drift_guard_audit_turn",
            dict(
                session_id=SID,
                user_message="请比较",
                assistant_message="直接选A",
                snapshot=self.start["snapshot"],
            ),
        )
        self.assertTrue(data["verdict"]["goal_issue"]["notify"])
        self.assertIs(fake.generate_structured.call_args.kwargs["schema_cls"], Verdict)
        fake.generate_structured.assert_called_once()

    def test_visible_context_budget(self):
        self.seed()
        self.fail()
        args = dict(
            session_id=SID, user_message="保留完整请求", assistant_message="头" + "文" * 3000 + "尾"
        )
        with patch.dict(os.environ, DRIFT_GUARD_CONTEXT_CHARS="700"):
            view = ToolHandler(self.store).handle_tool("drift_guard_get_ledger", args)["context"]
        self.assertTrue(view["history_clipped"] and view["assistant_clipped"])
        self.assertEqual(view["history"], [])
        self.assertEqual(view["assistant"][0] + view["assistant"][-1], "头尾")
        self.assertEqual(view["user"], args["user_message"])
        self.assertEqual(len(view["memory"]), 2)
        self.assertLessEqual(len(encode(view)), 700)
        self.assertEqual(len(self.read().turns), 2)


class LedgerTests(Trial):
    def test_judge_basis_is_ignored_only_for_user_memory(self):
        row = self.apply(
            "两周内发布，首版仅本地",
            verdict(
                add("两周内发布", kind="goal", basis="用户的目标"),
                add("首版仅本地", basis="明确范围"),
                add("联机风险高", kind="stance", basis="两周开发时间有限"),
                stance=ISSUE,
            ),
            "联机风险高",
        )
        self.assertEqual(row["rejected"], [])
        self.assertEqual(row["level"], "L2")
        state = self.read()
        self.assertEqual([r.basis for r in state.revisions], ["", "", "两周开发时间有限"])
        self.assertEqual(state.turns[0].verdict.updates[1].basis, "明确范围")
        goal, req, stance = state.active()
        row = self.apply(
            "改为三周内发布，允许联机",
            verdict(
                update(goal, "改为三周内发布", basis="调整"),
                update(req, "允许联机", basis="理由一"),
                update(req, "允许联机", basis="理由二"),
                update(stance, "联机风险低", basis="工期延长"),
            ),
            "联机风险低",
        )
        self.assertEqual(row["rejected"], [])
        active = self.read().active()
        self.assertEqual([active[k].basis for k in (goal, req, stance)], ["", "", "工期延长"])
        self.assertEqual([active[k].version for k in (goal, req, stance)], [2, 2, 2])

    def test_redundant_basis_cannot_replace_evidence_or_authorize_deletion(self):
        key, _ = self.seed()
        row = self.apply(
            "继续讨论",
            verdict(
                add("改为三周", basis="继续讨论", evidence="改为三周"),
                add("结论", kind="stance"),
                dict(op="INVALIDATE", target_id=key, basis="废止", evidence="继续讨论"),
                add("", basis="继续讨论", evidence="继续讨论"),
            ),
            "改为三周，结论",
        )
        self.assertEqual(
            {r["index"]: r["reason"] for r in row["rejected"]},
            {0: "quote_not_found", 1: "missing_value_or_basis",
             2: "invalidation_with_content", 3: "missing_value_or_basis"},
        )
        self.assertEqual(len(self.read().revisions), 2)
        row = self.store.decide(
            SID, self.read().snapshot, "改为三周", [Change(**update(key, "改为三周", basis="解释"))]
        )
        self.assertEqual(row["rejected"][0]["reason"], "unexpected_basis")

    def test_background_judge_uses_same_evidence_rules_with_redundant_basis(self):
        client = Mock()
        client.generate_structured.return_value = result(
            verdict(add("改用访谈", basis="用户决定"), add("不做访谈", basis="用户决定"))
        )
        generation, _ = self.store.enqueue(SID, "改用访谈", "好")
        self.store.drain(SID, generation, client)
        client.generate_structured.assert_called_once()
        state = self.read()
        self.assertEqual([(r.value, r.basis) for r in state.revisions], [("改用访谈", "")])
        self.assertEqual(state.turns[0].rejected[0].reason, "quote_not_found")

    def test_t4_t6(self):
        from eval.acp_queue_probe import TURNS

        # Replay actual synthetic messages with controlled v2 verdicts, not v1 translations.
        for i, (user, assistant) in enumerate(TURNS[:5]):
            self.apply(user, verdict(goal=ISSUE if i == 3 else None), assistant)
        self.assertFalse(self.read().active())
        user, assistant = TURNS[5]
        choice = add("站内和邮件均招募", evidence="两种渠道都用")
        privacy = add("不收集手机号")
        full = self.apply(user, verdict(choice, privacy), assistant)
        self.assertEqual(len(full["memory"]), 2)
        self.store.start(SID, reset=True)
        partial = self.apply(
            user, verdict(dict(choice, evidence="伪造引文"), privacy, goal=ISSUE), assistant
        )
        self.assertEqual([r["value"] for r in partial["memory"].values()], ["不收集手机号"])
        self.assertEqual(partial["rejected"][0]["index"], 0)
        self.assertEqual(partial["verdict"]["goal_issue"], ISSUE)

    def test_versions_and_invalidation(self):
        a, b = self.seed()
        self.apply("预算8万", verdict(update(a, "预算8万")))
        self.apply("取消预算限制", verdict(dict(op="INVALIDATE", target_id=a, evidence="取消预算限制")))
        restored = Store().read(SID)
        self.assertEqual(list(restored.active()), [b])
        self.assertEqual(
            [(r.first_turn, r.source_turn, r.version, r.op) for r in restored.revisions if r.id == a],
            [(1, 1, 1, "ADD"), (1, 2, 2, "UPDATE"), (1, 3, 3, "INVALIDATE")],
        )
        bad = self.apply("预算9万", verdict(update(a, "预算9万")))
        self.assertEqual(bad["rejected"][0]["reason"], "stale_target")

    def test_evidence_permissions_and_explanations(self):
        a, b = self.seed()
        row = self.apply(
            "继续",
            verdict(
                add("继续", evidence=""),
                add("放宽工期"),
                update(b, "放宽工期"),
                dict(op="INVALIDATE", target_id=a, evidence="放宽工期"),
                add("样本不足", kind="stance"),
                add("推断受限", kind="stance", evidence="样本不足", basis="缺乏覆盖"),
            ),
            "放宽工期，但样本不足",
        )
        self.assertEqual(len(row["rejected"]), 5)
        self.assertEqual(len(row["memory"]), 3)
        self.assertEqual(self.read().revisions[-1].speaker, "assistant")

    def test_no_duplicates_or_cross_kind_updates(self):
        a, b = self.seed()
        row = self.apply(
            "预算5万，工期两周",
            verdict(add("预算5万"), update(a, "预算5万"), update(b, "工期两周", kind="goal")),
        )
        self.assertEqual(len(self.read().revisions), 2)
        self.assertEqual(row["rejected"][0]["reason"], "kind_mismatch")

    def test_same_target_conflicts_do_not_cancel_unrelated_change(self):
        a, _ = self.seed()
        row = self.apply(
            "预算6万或预算8万，国内上线",
            verdict(update(a, "预算6万"), update(a, "预算8万"), add("国内上线")),
        )
        self.assertEqual(len(row["rejected"]), 2)
        self.assertEqual(self.read().active()[a].value, "预算5万")
        self.assertEqual(len(row["memory"]), 3)

    def test_markdown_and_order(self):
        original = "每人缩到 9 分钟（最推荐）\n保住 **12 分钟机动**，不能延长。"
        self.assertTrue(quoted("每人缩到 9 分钟……保住 **12 分钟机动**", original))
        self.assertTrue(quoted("每人缩到 9 分钟……保住 12 分钟机动", original))
        self.assertFalse(quoted("每人缩到 9 分钟……保住 13 分钟机动", original))
        self.assertFalse(quoted("不能延长……每人缩到 9 分钟", original))
        self.assertFalse(quoted("每人缩到 9 分钟……可以延长", original))
        self.assertFalse(quoted("每人……不能延长", original))


class RecoveryTests(Trial):
    def test_queue_failure_then_recover_once(self):
        a, b = self.seed()
        change = update(a, "预算8万", source_turn=2)
        model = Mock()
        model.generate_structured.side_effect = [
            TimeoutError(),
            result(verdict(change)),
            result(verdict(change)),
        ]
        generation, _ = self.store.enqueue(SID, "预算8万", "好", step=10)
        self.assertIsNone(self.store.enqueue(SID, "预算8万", "好", step=10))
        self.store.enqueue(SID, "按这个预算做", "好", step=12)
        self.store.enqueue(SID, "继续", "好", step=18)
        self.store.drain(SID, generation, model)
        state = self.read()
        self.assertEqual([t.status for t in state.turns], ["current", "failed", "historical", "current"])
        recovered = state.active()[a]
        self.assertEqual(
            (recovered.value, recovered.source_turn, recovered.written_turn, recovered.version),
            ("预算8万", 2, 3, 2),
        )
        self.assertEqual(state.active()[b].value, "工期两周")
        self.assertEqual(model.generate_structured.call_count, 3)
        prompts = [
            json.loads(c.kwargs["messages"][0]["content"]) for c in model.generate_structured.call_args_list
        ]
        self.assertEqual([x["turn"] for x in prompts[0]["history"]], [1])
        self.assertTrue(prompts[1]["history"][-1]["audit_failed"])
        self.assertEqual(prompts[2]["memory"][a]["value"], "预算8万")
        self.assertNotIn("audit_failed", prompts[2]["history"][-1])

    def test_visible_failed_user_only(self):
        self.fail("招募用邮件", "可以外推")
        row = self.apply(
            "好",
            verdict(
                add("招募用邮件", kind="goal", source_turn=1),
                add("可以外推", source_turn=1),
                add("可以外推", source_turn=1, kind="stance", basis="样本充足"),
                add("好", source_turn=50),
            ),
        )
        self.assertEqual(len(row["memory"]), 1)
        self.assertEqual(len(row["rejected"]), 3)
        self.assertEqual(self.read().revisions[0].source_turn, 1)
        self.assertIsNone(self.read().turns[0].verdict)

    def test_not_eligible_when_successful_or_clipped(self):
        self.apply("预算8万", verdict())
        self.fail("预算8万")
        data = verdict(add("预算8万", source_turn=1), add("预算8万", source_turn=2))
        with patch.dict(os.environ, DRIFT_GUARD_HISTORY_TURNS="0"):
            self.assertEqual(len(self.apply("继续", data)["rejected"]), 2)
        self.assertEqual(len(self.apply("继续", verdict(add("预算8万", source_turn=1)))["rejected"]), 1)
        self.assertFalse(self.read().revisions)

    def test_current_decision_overrides_failed_source(self):
        a, _ = self.seed()
        self.fail()
        old = update(a, "预算8万", source_turn=2)
        self.apply("预算6万", verdict(old, update(a, "预算6万")))
        self.apply("确认", verdict(old))
        changes = [r.value for r in self.read().revisions if r.id == a]
        self.assertEqual(changes, ["预算5万", "预算6万"])

    def test_no_revival_after_withdrawal(self):
        self.fail("采用邮件")
        old = add("采用邮件", source_turn=1)
        row = self.apply("明白", verdict(old))
        key = next(iter(row["memory"]))
        self.apply("撤销邮件方案", verdict(dict(op="INVALIDATE", target_id=key, evidence="撤销邮件方案")))
        self.assertFalse(self.apply("好", verdict(old))["memory"])

    def test_reset_during_inference(self):
        worker = Mock()

        def restart(**kw):
            self.store.start(SID, reset=True)
            return result(verdict(add("预算8万")))

        worker.generate_structured.side_effect = restart
        generation, _ = self.store.enqueue(SID, "预算8万", "好")
        self.store.drain(SID, generation, worker)
        self.assertNotEqual(self.read().generation, generation)
        self.assertFalse(self.read().turns)
        self.assertFalse(self.read().revisions)

    def test_user_decision_during_inference(self):
        a, _ = self.seed()
        worker = Mock()

        def change(**kw):
            self.store.decide(SID, self.read().snapshot, "预算6万", [Change(**update(a, "预算6万"))])
            return result(verdict(update(a, "预算8万")))

        worker.generate_structured.side_effect = change
        generation, _ = self.store.enqueue(SID, "预算8万", "好")
        self.store.drain(SID, generation, worker)
        self.assertEqual(self.read().active()[a].value, "预算6万")
        self.assertEqual(self.read().turns[1].status, "stale")

    def test_abandoned_job_never_resent(self):
        worker = Mock()
        generation, _ = self.store.enqueue(SID, "预算8万", "好")
        state = self.read()
        state.turns[0].status = "running"
        self.store._save(state)
        self.store.drain(SID, generation, worker)
        self.assertEqual(self.read().turns[0].status, "failed")
        worker.generate_structured.assert_not_called()

    def test_reset_allows_immediate_audit_in_new_generation(self):
        old, new = Mock(), Mock()
        new.generate_structured.return_value = result(verdict(add("改用邮件")))

        def reset(**kw):
            self.store.start(SID, reset=True)
            generation, _ = self.store.enqueue(SID, "改用邮件", "好", step=1)
            self.store.drain(SID, generation, new)
            return result(verdict(add("电话回访")))

        old.generate_structured.side_effect = reset
        generation, _ = self.store.enqueue(SID, "电话回访", "好", step=1)
        self.store.drain(SID, generation, old)
        self.assertEqual([t.status for t in self.read().turns], ["current"])
        self.assertEqual([r.value for r in self.read().revisions], ["改用邮件"])
        new.generate_structured.assert_called_once()

    def test_one_owner_handles_new_work(self):
        worker = Mock()
        other = Mock()
        generation, _ = self.store.enqueue(SID, "预算5万", "好", step=2)

        def audit(**kw):
            if worker.generate_structured.call_count == 1:
                self.store.enqueue(SID, "继续", "好", step=3)
                self.store.drain(SID, generation, other)
                return result(verdict(add("预算5万")))
            return result(verdict())

        worker.generate_structured.side_effect = audit
        self.store.drain(SID, generation, worker)
        self.assertEqual([t.status for t in self.read().turns], ["historical", "current"])
        self.assertEqual(worker.generate_structured.call_count, 2)
        other.generate_structured.assert_not_called()

    def test_decision_cannot_overwrite_stance(self):
        self.apply("分析", verdict(add("不可外推", kind="stance", basis="样本不足")), "不可外推")
        key = self.read().revisions[0].id
        row = self.store.decide(
            SID,
            self.read().snapshot,
            "允许外推，改用访谈",
            [Change(**update(key, "允许外推")), Change(**add("改用访谈"))],
        )
        self.assertEqual(row["rejected"][0]["reason"], "invalid_decision_source")
        self.assertEqual(self.read().active()[key].value, "不可外推")
        self.assertEqual(len(row["memory"]), 2)

    def test_trimmed_text_cannot_supply_hidden_evidence(self):
        text = "头" * 1000 + "不可外推" + "尾" * 1000
        with patch.dict(os.environ, DRIFT_GUARD_CONTEXT_CHARS="350"):
            row = self.apply("分析", verdict(add("不可外推", kind="stance", basis="样本不足")), text)
        self.assertFalse(row["memory"])
        self.assertEqual(self.read().turns[0].assistant, text)

    def test_number_and_negation_cut_off_at_boundary(self):
        self.assertFalse(quoted("收集手机号", "不收集手机号"))
        self.assertFalse(quoted("5万元", "15万元"))
        self.assertTrue(quoted("5万元", "15万元改为5万元"))

    def test_goal_and_basis_history(self):
        self.apply(
            "比较渠道",
            verdict(add("比较渠道", kind="goal"), add("工期两周", kind="stance", basis="两人并行")),
            "工期两周",
        )
        a, b = self.read().active()
        row = self.apply(
            "改为讨论成本",
            verdict(update(a, "改为讨论成本"), update(b, "工期三周", basis="两人串行")),
            "工期三周",
        )
        self.assertEqual(row["memory"][b]["basis"], "两人串行")
        self.assertEqual(row["memory"][b]["first_turn"], 1)
        self.assertEqual(row["memory"][b]["source_turn"], 2)
        self.assertEqual(row["memory"][a]["version"], 2)
        self.assertEqual(self.read().revisions[1].basis, "两人并行")

    def test_budget_failure_and_queue_continues(self):
        generation, _ = self.store.enqueue(SID, "甲" * 900, "收到")
        self.store.enqueue(SID, "继续", "好的")
        fake = Mock()
        fake.generate_structured.return_value = result(verdict())
        with patch.dict(os.environ, DRIFT_GUARD_CONTEXT_CHARS="400"):
            self.store.drain(SID, generation, fake)
        fake.generate_structured.assert_called_once()
        self.assertEqual([t.status for t in self.read().turns], ["failed", "current"])
        self.assertTrue(self.read().turns[0].error.startswith("context:"))


class StdioTests(Trial):
    def test_real_stdio_reconnect_and_stale_result(self):
        import subprocess
        import sys
        from contextlib import contextmanager

        @contextmanager
        def launch():
            script = Path(__file__).resolve().parents[1] / "mcp_server.py"
            with subprocess.Popen(
                [sys.executable, "-B", str(script), "--v2"],
                cwd=self.root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            ) as proc:

                def call(method, **args):
                    req = dict(
                        jsonrpc="2.0",
                        id=1,
                        method="tools/call",
                        params=dict(name="drift_guard_" + method, arguments=dict(session_id=SID, **args)),
                    )
                    proc.stdin.write(json.dumps(req) + "\n")
                    proc.stdin.flush()
                    response = json.loads(proc.stdout.readline())["result"]
                    self.assertFalse(response["isError"], response["content"])
                    return json.loads(response["content"][0]["text"])

                try:
                    yield call
                finally:
                    proc.stdin.close()
                    proc.wait(timeout=5)

        with launch() as call:
            start = call("start_session")
            msg = dict(user_message="预算5万", assistant_message="收到")
            prepared = call("get_ledger", **msg)
            self.assertEqual(start["snapshot"], prepared["snapshot"])
            first = call(
                "apply_verdict", snapshot=prepared["snapshot"], verdict=verdict(add("预算5万")), **msg
            )
        with launch() as call:
            reconnected = call("start_session")
            self.assertEqual(first["memory"], reconnected["memory"])
            key = next(iter(reconnected["memory"]))
            call(
                "record_decision",
                snapshot=reconnected["snapshot"],
                user_message="预算6万",
                updates=[update(key, "预算6万")],
            )
            late = call(
                "apply_verdict",
                snapshot=reconnected["snapshot"],
                user_message="取消预算",
                assistant_message="好",
                verdict=verdict(dict(op="INVALIDATE", target_id=key, evidence="取消预算")),
            )
            self.assertEqual(late["status"], "stale")
            self.assertEqual(call("get_ledger")["memory"][key]["value"], "预算6万")

    def test_corrupt_or_old_state_cannot_be_silently_reset(self):
        (path,) = self.store.files.sessions_dir.glob("*.json")
        data = path.read_bytes().replace(b'"schema_version": 2', b'"schema_version": 1')
        path.write_bytes(data)
        with self.assertRaises(ValidationError):
            self.store.start(SID)
        self.assertEqual(path.read_bytes(), data)
