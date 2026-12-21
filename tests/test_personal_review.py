"""No real login, model invocation or user profile."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from adapters import codex_personal as hook
from adapters.personal_review import counts, html, reply, code
from core.v2.store import Store
from core.v2.schemas import Session, Turn


def verdict(reason="", goal=False, updates=None):
    issue = {"reason": reason, "notify": True} if reason else None
    return dict(
        stance_issue=issue, goal_issue=issue if goal else None, updates=updates or []
    )


class Recap(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="DG 本机 ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.project = self.base / "project"
        self.project.mkdir()
        self.store = Store(self.base / "store")
        self.dispatch = Mock()
        self.sid = hook.session_key(self.project, "a")
        self.seq = 0

    def send(self, text, session="a", **extra):
        self.seq += 1
        data = dict(
            cwd=str(self.project),
            turn_id=str(self.seq),
            session_id=session,
            hook_event_name="UserPromptSubmit",
            prompt=text,
        )
        data.update(extra)
        out = hook.process(data, self.project, self.store, self.dispatch, deadline=0)
        return out.get("hookSpecificOutput", {}).get("additionalContext", "")

    def audit(self, user, assistant, result):
        self.store.apply(
            self.sid, self.store.read(self.sid).snapshot, user, assistant, result
        )

    def test_isolated_and_no_claim(self):
        self.assertIn("暂无记录", self.send("DG 复盘"))
        self.assertFalse(self.store.sessions())
        self.assertFalse(self.send("DG 复盘", agent_id="sub"))
        self.assertFalse(self.send("DG 复盘", cwd=str(self.base)))
        self.assertFalse(self.send("请先 DG 复盘"))
        self.send(hook.OPEN)
        self.assertIn("完成一轮", self.send("DG 复盘"))
        private = "</p><script>alert(1)</script>"
        self.audit("原始私密内容", "不应回传", verdict(private, True))
        path = self.store.files.path_for(hook.digest(self.sid))
        before = path.read_bytes()
        with patch.object(self.store, "before_reply", side_effect=AssertionError):
            text = self.send("  DG 复盘\n")
            self.assertEqual(text, self.send("DG 复盘"))
        self.assertEqual(path.read_bytes(), before)
        self.assertNotIn("原始私密内容", text)
        self.assertNotIn("不应回传", text)
        self.assertNotIn(private, text)
        self.assertIn("标记潜在偏移 1 轮", text)
        self.assertIn("本地已领取提醒 0 轮", text)
        self.assertIn("暂无记录", self.send("DG 复盘", "b"))
        self.dispatch.assert_not_called()
        dest = self.base / "store/reviews" / (code(self.sid) + ".html")
        self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
        content = dest.read_text()
        self.assertIn("原始私密内容", content)
        self.assertIn("可供下轮领取", content)
        self.assertIn("独立判断 / 目标守护", content)
        self.assertIn("&lt;script&gt;", content)
        self.assertNotIn("<script>", content)
        self.assertIn("default-src 'none'", content)
        self.assertIn("Drift-Guard L2", self.send("继续"))
        self.assertIn("已领取提醒 1 轮", self.send("DG 复盘"))
        self.assertIn("暂无后续完整问答", dest.read_text())
        self.assertFalse(self.send("再继续"))
        self.audit("下一问", "后续原话", verdict())
        self.send(hook.CLOSE)
        text = self.send("DG 复盘")
        self.assertIn("已关闭", text)
        self.assertNotIn("后续原话", text)
        self.assertIn("后续原话", dest.read_text())
        self.assertFalse(self.store.read(self.sid).enabled)

    def test_decisions_failures_and_historical(self):
        state = Session(schema_version=2, session_id="n")
        for i, status in enumerate(
            [
                "decision",
                "failed",
                "stale",
                "running",
                "pending",
                "historical",
                "current",
            ]
        ):
            state.turns.append(
                Turn(
                    turn=i + 1, queued=1.0, user="hey", assistant="reply", status=status
                )
            )
        from core.v2.schemas import Verdict, Receipt

        state.turns[-2].verdict = Verdict.model_validate(verdict("too late"))
        state.turns[-2].finished = 5.0
        state.turns[-1].verdict = Verdict.model_validate(verdict("corrected"))
        state.turns[-1].receipt = Receipt(
            level="L0", at=2.0, channel="mcp", resolved=["stance_issue"]
        )
        state.turns[-1].finished = 3.0
        c = counts(state)
        self.assertEqual(
            [
                c[k]
                for k in (
                    "total",
                    "done",
                    "pending",
                    "failed",
                    "stale",
                    "historical",
                    "flagged",
                    "claimed",
                    "median",
                )
            ],
            [6, 2, 2, 1, 1, 1, 2, 0, 3.0],
        )
        page = html(state)
        self.assertIn("已过期", page)
        self.assertIn("已处理，无需提醒", page)
        self.assertIn("第 2 轮复核失败", page)

    def test_active_revisions_and_error_fallback(self):
        self.send(hook.OPEN)
        user = "周末必须写完两个项目。"
        with patch.dict(os.environ, DRIFT_GUARD_SOURCE_MEMORY="1"):
            self.audit(
                user,
                "知道了",
                verdict(
                    updates=[
                        dict(
                            op="ADD", kind="goal", value="总结", evidence="写完两个项目"
                        )
                    ]
                ),
            )
            old = self.store.read(self.sid)
            self.assertEqual(counts(old)["goals"], 1)
            self.assertIn(user, html(old))
            self.audit(
                "这个目标作废。",
                "好的",
                verdict(
                    updates=[
                        dict(
                            op="INVALIDATE",
                            target_id=next(iter(old.active())),
                            evidence="这个目标作废",
                        )
                    ]
                ),
            )
        self.assertEqual(counts(self.store.read(self.sid))["goals"], 0)
        self.assertNotIn(user, html(self.store.read(self.sid)))
        (self.base / "other").mkdir()
        (self.base / "store/reviews").symlink_to(self.base / "other")
        self.assertIn("生成失败", reply(old, self.base / "store"))
        self.assertFalse(list((self.base / "other").iterdir()))

    def test_review_does_not_enqueue_or_rewrite_pair(self):
        self.send(hook.OPEN)
        self.send("ordinary")
        pair = self.store.files.hook_state_dir / (self.sid + ".pair")
        before = pair.read_bytes()
        self.send(hook.REVIEW, turn_id="ctrl")
        self.send(
            "",
            turn_id="ctrl",
            hook_event_name="Stop",
            stop_hook_active=False,
            last_assistant_message="control result",
        )
        self.dispatch.assert_not_called()
        self.assertEqual(before, pair.read_bytes())
        state = self.store.read(self.sid)
        self.store.enqueue(self.sid, "other", "text", step=1)
        self.assertIn("等待 1", self.send("DG 复盘"))
        self.assertEqual(state.sequence + 1, self.store.read(self.sid).sequence)
