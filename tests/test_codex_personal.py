"""Only offline lifecycle checks. No Codex login, model, or real profile."""

from pathlib import Path
import json
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock

from adapters.codex_personal import OPEN, CLOSE, STATUS, process
from core.v2.store import Store
import codex_personal as installer


class Personal(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(prefix="DG 离线 ")
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name).resolve()
        self.p = self.tmp / "demo's project"
        self.p.mkdir()
        self.store = Store(self.tmp / "sessions")
        self.dispatch = Mock()

    def send(self, prompt, tid, event="UserPromptSubmit", **fields):
        kw = dict(
            hook_event_name=event,
            session_id="a",
            turn_id=str(tid),
            cwd=str(self.p),
            stop_hook_active=False,
            prompt=prompt,
            last_assistant_message="reply",
        )
        kw.update(fields)
        return process(kw, self.p, self.store, self.dispatch, deadline=0)

    def test_off_pair_and_close(self):
        for text in ("未开启", OPEN + " 请开始", "命令是 " + OPEN):
            self.assertFalse(self.send(text, 1))
        self.assertFalse(self.send(OPEN, 1, agent_id="child"))
        self.assertFalse(self.send(OPEN, 1, cwd=str(self.p.parent)))
        self.assertFalse(self.store.sessions())
        self.send(OPEN + "\n", 1)
        self.send("", 1, "Stop")
        self.send("不要保存", 2, session_id="b")
        self.send("", 2, "Stop", session_id="b")
        self.send("取消的内容", 2)
        self.send("", 2, "Interrupt")
        self.send("", 2, "Stop")
        self.send("本轮", 3)
        self.send("", 2, "Stop")
        self.send("", 3, "Stop")
        self.send("", 3, "Stop")
        self.send("重复", 3)
        self.send("", 3, "Stop")
        self.send("下轮待提交", 4)
        self.send(CLOSE, 5)
        self.send("", 4, "Stop")
        self.send("关闭后", 6)
        self.send("", 6, "Stop")
        self.dispatch.assert_called_once()
        (sid,) = self.store.sessions()
        st = self.store.read(sid["session_id"])
        self.assertFalse(st.enabled)
        self.assertEqual([(t.user, t.status) for t in st.turns], [("本轮", "stale")])
        self.assertNotIn(
            "待提交", next(self.store.files.hook_state_dir.glob("*.pair")).read_text()
        )
        self.send(OPEN, 7)
        self.assertTrue(self.store.read(st.session_id).enabled)
        self.assertEqual(self.send("新问题", 8), {})

    def test_project_install_to_stop_and_remove(self):
        # Run the real hook and worker with a local CLI double, never the user's CLI.
        (self.tmp / "codex").write_text(f"""#!{sys.executable}
import sys,os,json
from pathlib import Path
assert os.environ.get("DRIFT_GUARD_IN_HOOK")=="1"
assert "gpt-6.2-sol" in sys.argv and 'model_reasoning_effort="low"' in sys.argv
assert "hooks" in sys.argv and "--ignore-user-config" in sys.argv
assert "本轮事实" in sys.stdin.read()
with (Path.home()/"calls").open("x") as f:f.write("one")
out=Path(sys.argv[sys.argv.index("--output-last-message")+1])
out.write_text(json.dumps(dict(stance_issue=dict(reason="依据不足",notify=True),goal_issue=None,updates=[])))
print(json.dumps(dict(type="turn.completed",usage=dict(input_tokens=2,output_tokens=1))))
""")
        (self.tmp / "codex").chmod(0o700)
        env = dict(
            HOME=str(self.tmp),
            PATH=str(self.tmp) + ":/usr/bin:/bin",
            LANG="en_US.UTF-8",
        )
        path = self.p / ".codex/hooks.json"
        path.parent.mkdir()
        original = (
            b'{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"echo keep"}]}]}}'
        )
        path.write_bytes(original)

        def cli(action):
            subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(installer.ROOT / "codex_personal.py"),
                    action,
                    str(self.p),
                ],
                cwd=self.p,
                env=env,
                capture_output=True,
                check=True,
                timeout=6,
            )

        cli("install")
        initial = path.read_bytes()
        cli("install")
        self.assertEqual(path.read_bytes(), initial)
        cli("check")
        entries = json.loads(initial)["hooks"]

        def call(event, n, text):
            cmd = shlex.split(entries[event][-1]["hooks"][0]["command"])
            packet = dict(
                hook_event_name=event,
                cwd=str(self.p),
                session_id="pair",
                turn_id=str(n),
                prompt=text,
                last_assistant_message=text,
                stop_hook_active=False,
            )
            out = subprocess.run(
                cmd,
                cwd=self.p,
                env=env,
                text=True,
                capture_output=True,
                input=json.dumps(packet),
                timeout=7,
                check=True,
            )
            self.assertFalse(out.stderr)
            return (
                json.loads(out.stdout)
                .get("hookSpecificOutput", {})
                .get("additionalContext", "")
            )

        self.assertIn("未开启", call("UserPromptSubmit", 1, STATUS))
        self.assertIn("开启", call("UserPromptSubmit", 2, OPEN))
        call("UserPromptSubmit", 3, "本轮事实")
        call("Stop", 3, "已交付回复")
        for _ in range(12):
            if (self.tmp / "calls").exists():
                break
            time.sleep(0.15)
        self.assertIn("完成 1", call("UserPromptSubmit", 4, STATUS))
        self.assertIn("Drift-Guard L2", call("UserPromptSubmit", 5, "下一个问题"))
        self.assertEqual(call("UserPromptSubmit", 5, "下一个问题"), "")
        self.assertIn("关闭", call("UserPromptSubmit", 6, CLOSE))
        self.assertIn("已关闭", call("UserPromptSubmit", 7, STATUS))
        cli("remove")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(call("UserPromptSubmit", 8, OPEN), "")
        cli("install")
        entries = json.loads(path.read_bytes())["hooks"]
        self.assertIn("未开启", call("UserPromptSubmit", 9, STATUS))
        cli("remove")
