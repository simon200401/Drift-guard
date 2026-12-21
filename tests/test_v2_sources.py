"""Evidence-first memory: no live CLI or user data."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.v2 import sources
from core.v2.mcp import ToolHandler
from core.v2.prompts import encode
from core.v2.schemas import Change
from core.v2.store import Store, summary


class SourceMemory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {sources.FLAG: "1"})
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(Path(temp.name))
        self.sid = "synthetic"
        self.store.start(self.sid)

    def read(self):
        return self.store.read(self.sid)

    def apply(self, user, *updates, assistant="收到"):
        return self.store.apply(
            self.sid,
            self.read().snapshot,
            user,
            assistant,
            dict(stance_issue=None, goal_issue=None, updates=list(updates)),
        )

    def preview(self):
        return ToolHandler(self.store).handle_tool(
            "drift_guard_get_ledger",
            dict(
                session_id=self.sid, user_message="下一问", assistant_message="下一答"
            ),
        )

    def add(self, quote, value="已获批"):
        return dict(op="ADD", kind="requirement", evidence=quote, value=value)

    def test_raw_summary_never_authorizes_an_unobserved_negative(self):
        raw = "有个群主说可以帮我转发"
        claim = "群主表示可转发，尚未转化为订单"
        self.apply(raw, self.add(raw, claim))
        self.assertEqual(self.read().turns[0].verdict.updates[0].value, claim)
        self.assertNotIn("尚未转化", encode(self.preview()))
        self.assertEqual(next(iter(self.read().active().values())).value, raw)

    def test_old_file_reprojects_without_mutating_history(self):
        with patch.dict(os.environ, {sources.FLAG: "0"}):
            self.apply("只能先问问", self.add("只能先问问"))
            self.assertIn("已获批", encode(self.preview()))
        original = self.read().model_dump_json()
        self.assertNotIn("已获批", encode(self.preview()))
        self.assertEqual(self.read().model_dump_json(), original)

    def test_qualifier_around_partial_quote(self):
        self.apply(
            "标题没问题。如果总部书面同意，才能发布照片。预算另谈。",
            self.add("发布照片", "可公开发布照片"),
        )
        (row,) = self.preview()["memory"].values()
        self.assertEqual(row["value"], "如果总部书面同意，才能发布照片。")
        self.assertEqual(row["focus"], "发布照片")

    def test_restore_gap_instead_of_concatenating_fragments(self):
        msg = "本周可以在内测使用，不能对外，只有通过审核才能开放给用户。"
        self.apply(msg, self.add("本周可以……开放给用户"))
        self.assertEqual(next(iter(self.preview()["memory"].values()))["value"], msg)

    def test_siblings_same_sentence_are_separate(self):
        self.apply(
            "预算上限五千，工期只剩两周。",
            self.add("预算上限五千"),
            self.add("工期只剩两周"),
        )
        self.assertEqual(len(self.read().active()), 2)
        a, b = self.read().active()
        self.apply(
            "预算提到六千。",
            dict(op="UPDATE", target_id=a, value="提到八千", evidence="预算提到六千"),
        )
        data = self.preview()["context"]["memory"]
        self.assertIn("六千", data[a]["value"])
        self.assertIn("五千", data[a]["before_edit"]["value"])
        self.assertEqual(data[b]["focus"], "工期只剩两周")
        self.assertNotIn("八千", encode(data))

    def test_short_selection_retains_exact_option_separately(self):
        self.apply("有哪种方式？", assistant="A 先访谈再排期，B 直接发版。")
        self.apply("那就选 A", self.add("那就选 A", "提议原文：先访谈再排期"))
        for i in range(8):
            self.apply(str(i))
        d = self.preview()["context"]
        self.assertFalse(any(h["turn"] == 1 for h in d["history"]))
        (m,) = d["memory"].values()
        self.assertEqual(m["value"], "那就选 A")
        self.assertEqual(m["assistant_option"], "先访谈再排期")

    def test_missing_option_is_not_invented(self):
        self.apply("给我选项", assistant="只谈可行性")
        self.apply("先按第一种", self.add("先按第一种", "提议原文：全量上线"))
        self.assertNotIn("全量上线", encode(self.preview()))

    def test_user_decision_still_requires_source(self):
        self.store.decide(
            self.sid,
            self.read().snapshot,
            "可以考虑两天试用",
            [
                Change.model_validate(self.add("已确定试用")),
                Change.model_validate(self.add("考虑两天试用", "无限期试用")),
            ],
        )
        state = self.read()
        self.assertEqual(len(state.turns[0].rejected), 1)
        self.assertNotIn("无限期", encode(summary(state)))

    def test_invalidated_entry_is_not_shown(self):
        self.apply("先留校内场地", self.add("先留校内场地"))
        (key,) = self.read().active()
        self.apply(
            "校内场地取消",
            dict(op="INVALIDATE", target_id=key, evidence="校内场地取消"),
        )
        self.assertFalse(self.preview()["memory"])

    def test_assessment_is_not_a_user_choice(self):
        self.apply(
            "先聊聊成本",
            dict(
                op="ADD",
                kind="stance",
                value="宜先试用",
                basis="成本有限",
                evidence="优先小范围试用",
            ),
            assistant="建议优先小范围试用",
        )
        (item,) = self.preview()["context"]["memory"].values()
        self.assertEqual(
            (item["speaker"], item["authority"]), ("assistant", "assessment")
        )

    def test_repeated_excerpt_keeps_the_later_reversal(self):
        user = "曾经考虑全量上线。现在决定放弃全量上线。"
        self.apply(user, self.add("全量上线", "已决定上线"))
        (item,) = self.preview()["memory"].values()
        self.assertEqual(item["value"], user)

    def test_new_source_mode_does_not_confuse_interpretation_with_user_text(self):
        self.apply("只是有意向", self.add("只是有意向", "已确定参加"))
        (m,) = self.preview()["memory"].values()
        self.assertEqual(m["authority"], "user_text")
        self.assertEqual(m["value"], "只是有意向")
        self.assertNotIn("已确定参加", encode(self.preview()["context"]["memory"]))

    def test_budget_is_enforced(self):
        self.apply("A" * 350, self.add("A" * 40))
        with patch.dict(os.environ, DRIFT_GUARD_CONTEXT_CHARS="250"):
            with self.assertRaises(ValueError):
                self.preview()

    def test_short_decision_keeps_options_as_context_not_authorization(self):
        options = "1. 活泼版《去散步》\n2. 安静版《纸上散步》"
        self.apply("给两个标题", assistant=options)
        self.store.decide(
            self.sid,
            self.read().snapshot,
            "第二种就挺好，按它来。",
            [
                Change.model_validate(
                    self.add("第二种就挺好，按它来。", "全部备选均获批准")
                )
            ],
        )
        for i in range(7):
            self.apply(str(i))
        view = self.preview()["context"]
        (m,) = view["memory"].values()
        self.assertEqual(m["assistant_options"], options)
        self.assertEqual(m["value"], "第二种就挺好，按它来。")
        self.assertNotIn("全部备选", encode(view))
        self.assertNotIn("纸上散步", encode(view["history"]))

    def test_long_answer_not_included_or_truncated_into_an_option(self):
        self.apply("说说方案", assistant="A 先试用" + "其余" * 300)
        self.apply("选择第二种", self.add("选择第二种"))
        (entry,) = self.preview()["memory"].values()
        self.assertNotIn("assistant_options", entry)
        self.assertNotIn("其余", encode(entry))

    def test_same_short_answer_can_refer_to_different_choices(self):
        self.apply("给我标题", assistant="1. 夏天 2. 冬天")
        self.apply("选第二种", self.add("选第二种"))
        self.apply("给我颜色", assistant="1. 红色 2. 蓝色")
        self.apply("选第二种", self.add("选第二种"))
        self.assertEqual(len(self.read().active()), 2)

    def test_failed_turn_backfill_uses_original_sentence(self):
        from unittest.mock import Mock

        gen, _ = self.store.enqueue(
            self.sid, "如果有人报名，才会开放夜场。", "好的", step=1
        )
        client = Mock()
        client.generate_structured.side_effect = TimeoutError()
        self.store.drain(self.sid, gen, client)
        self.apply("继续", dict(self.add("开放夜场", "夜场已开"), source_turn=1))
        (item,) = self.preview()["memory"].values()
        self.assertEqual((item["source_turn"], item["written_turn"]), (1, 2))
        self.assertEqual(item["value"], "如果有人报名，才会开放夜场。")

    def test_evidence_trajectory_never_rewrites_old_version(self):
        self.apply("不允许公开录音。", self.add("不允许公开录音。"))
        (key,) = self.read().active()
        self.apply(
            "同意公开前十秒。",
            dict(
                op="UPDATE",
                target_id=key,
                value="完整录音获准",
                evidence="同意公开前十秒。",
            ),
        )
        item = self.preview()["context"]["memory"][key]
        self.assertEqual(item["value"], "同意公开前十秒。")
        self.assertEqual(
            item["before_edit"], dict(source_turn=1, value="不允许公开录音。")
        )
        self.assertEqual(self.read().revisions[0].value, "不允许公开录音。")
