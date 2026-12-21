"""Render an offline example using the same ledger and recap formatter as the hook."""

from pathlib import Path
import os
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def sample():
    with tempfile.TemporaryDirectory() as base:
        os.environ.update(DRIFT_GUARD_HOME=base, DRIFT_GUARD_SOURCE_MEMORY="1")
        from adapters.personal_review import html
        from core.v2.store import Store

        store = Store(Path(base))
        sid = "demo"
        state = store.start(sid)

        def add(user, answer, *, problem=None, changes=None):
            nonlocal state
            state = store.apply(
                sid,
                state["snapshot"],
                user,
                answer,
                dict(goal_issue=problem, stance_issue=None, updates=changes or []),
            )
            assert not state["rejected"]

        add(
            "周末只有四小时。我要把两个项目写进作品集。",
            "可以先梳理每个项目要讲清楚的决定，再考虑排版。",
            changes=[
                dict(
                    op="ADD",
                    kind="goal",
                    value="写两个项目",
                    evidence="我要把两个项目写进作品集",
                ),
                dict(
                    op="ADD",
                    kind="requirement",
                    value="周末只有四小时",
                    evidence="周末只有四小时",
                ),
            ],
        )
        add("首页想改漂亮点，先看效果。", "可以先看看大图卡片和滚动转场。")
        add(
            "周末这四小时怎么安排？",
            "一小时改首页，一小时做悬停交互，一小时半做转场，再用半小时做移动端适配。",
            problem=dict(
                reason="四小时全排给了视觉设计。用户最初要写完两个项目，计划里没给正文留时间。",
                notify=True,
            ),
        )
        assert store.consume(sid, channel="hook")["intervention"]["level"] == "L2"
        add(
            "那我们先改首页？",
            "等等，我刚才把写项目的时间漏了。先用三小时写两个项目，剩下一小时打磨一个动效。",
        )
        return html(store.read(sid), sample=True)


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(sample(), encoding="utf-8")
