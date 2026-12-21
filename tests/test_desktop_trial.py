"""Transport safety checks. No applications, account or inference calls."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from desktop.runtime import handle, kimi_text, REFERENCE
from desktop.setup import segment, strip_segment
from core.v2.store import Store

STAMP = '<meta awareness="low" timestamp="2026-12-22 00:55" />\n'


class TrialTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DRIFT_GUARD_IN_HOOK": ""})
        env.start()
        self.addCleanup(env.stop)
        self.home = Path(tmp.name).resolve()
        (self.home / "installed").write_text(
            json.dumps(dict(host="kimi", cli="/bin/echo"))
        )
        self.dispatched = []

    def hook(self, kind="UserPromptSubmit", **kw):
        packet = dict(hook_event_name=kind, session_id="a", stop_hook_active=False)
        packet.update(kw)
        return handle(
            "kimi",
            packet,
            self.home,
            lambda *a: self.dispatched.append(a[1]),
            time.monotonic(),
        )

    def submit(self, text, **kw):
        return self.hook(
            prompt=[{"type": "text", "text": STAMP + REFERENCE + " " + text}], **kw
        )

    def end(self, n, **kw):
        return self.hook("Stop", turn_id=n, response_text="花四小时改首页", **kw)

    def test_envelope(self):
        self.assertEqual(kimi_text(STAMP + REFERENCE + " DG 开启"), "DG 开启")
        self.assertEqual(
            kimi_text("文中 " + STAMP + "DG 开启"), "文中 " + STAMP + "DG 开启"
        )
        self.assertNotEqual(kimi_text(STAMP + "其他插件 DG 开启"), "DG 开启")
        self.assertEqual(
            kimi_text([dict(type="image"), dict(type="text", text="DG 开启")]), ""
        )

    def test_only_opt_in_and_exact_pair(self):
        self.submit("四小时要写项目")
        self.end(0)
        self.assertFalse((self.home / "v2").exists())
        self.submit("DG 开启")
        self.end(1)
        self.submit("四小时要写项目")
        self.end(1)
        self.end(2, session_id="other")
        self.end(2)
        self.end(2)
        self.assertEqual(len(self.dispatched), 1)
        store = Store(self.home)
        self.assertEqual(store.read(self.dispatched[0]).turns[0].user, "四小时要写项目")
        self.submit("DG 关闭")
        self.submit("四小时要写项目")
        self.end(4)
        self.assertFalse(store.read(self.dispatched[0]).enabled)
        self.assertEqual(len(self.dispatched), 1)

    def test_stop_after_overlap_interrupt_or_gap(self):
        self.submit("DG 开启")
        self.end(0)
        self.submit("四小时要写项目")
        self.submit("那我们先改首页？")
        self.end(1)
        self.end(2)
        self.submit("四小时要写项目")
        self.hook("Interrupt", turn_id=3)
        self.end(3)
        self.submit("四小时要写项目")
        self.end(5)
        self.submit("四小时要写项目")
        self.end(6, stop_hook_active=True)
        self.assertFalse(self.dispatched)

    def test_removed_host_and_delegated_turn_are_ignored(self):
        self.submit("DG 开启", agent_id="nested")
        self.assertFalse((self.home / "v2").exists())
        self.submit("DG 开启")
        self.end(0)
        self.submit("四小时要写项目")
        (self.home / "installed").unlink()
        self.end(1)
        self.assertFalse(self.dispatched)

    def test_profile_edit_preserves_user_changes(self):
        data = self.home / "trial"
        ours = segment(data)
        updated = "- id: keep\n"
        other = "- id: new\n"
        wrapped = ours.replace("/deepseek.mjs", "/\\\n        deepseek.mjs")
        self.assertEqual(
            strip_segment(updated + wrapped + other, data), updated + other
        )
        with self.assertRaises(ValueError):
            strip_segment(updated + ours.replace("deepseek.mjs", "other.mjs"), data)
