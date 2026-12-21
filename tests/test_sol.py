"""Offline contract for one isolated CLI invocation. No token use."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from adapters import codex_sol as sol
from core.v2.schemas import Verdict
from core.v2.engine import judge


class SolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.marker = self.home / "installed"
        self.client = sol.SolJudge("codex", self.home)

    @patch("adapters.codex_sol.subprocess.run")
    def test_revoked_installation_does_not_send(self, run):
        with self.assertRaises(RuntimeError):
            judge(self.client, {})
        run.assert_not_called()

    @patch("adapters.codex_sol.subprocess.run")
    def test_wire_and_isolation(self, run):
        def invoke(cmd, **kw):
            self.assertIn("private marker", kw["input"])
            self.assertNotIn("private marker", str(cmd))
            for flag in [
                "--ephemeral",
                "--no-subagents",
                "--ignore-user-config",
                "--json",
                "read-only",
            ]:
                self.assertIn(flag, cmd)
            self.assertEqual(cmd[cmd.index("-m") + 1], sol.MODEL)
            self.assertIn('model_reasoning_effort="low"', cmd)
            self.assertIn(
                "hooks", [cmd[n + 1] for n, k in enumerate(cmd) if k == "--disable"]
            )
            self.assertNotIn("OPENAI_API_KEY", kw["env"])
            self.assertNotIn("CODEX_THREAD_ID", kw["env"])
            self.assertEqual(kw["env"]["DRIFT_GUARD_IN_HOOK"], "1")
            folder = Path(kw["cwd"])
            self.assertNotEqual(folder, Path.cwd())
            schema = Path(cmd[cmd.index("--output-schema") + 1])
            self.assertEqual(folder, schema.parent)
            self.assertEqual(
                set(json.loads(schema.read_text())["required"]),
                set(Verdict.model_fields),
            )
            output = Path(cmd[cmd.index("--output-last-message") + 1])
            output.write_text('{"goal_issue":null,"stance_issue":null,"updates":[]}')
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout='{"type":"turn.completed","usage":{"input_tokens":123,"output_tokens":25,"other":"private marker"}}',
            )

        run.side_effect = invoke
        self.marker.touch()
        with patch.dict(
            "os.environ", OPENAI_API_KEY="hidden", CODEX_THREAD_ID="hidden"
        ):
            stats = self.client.metrics
            v, m = judge(self.client, dict(user="private marker"))
            self.assertEqual(v.updates, [])
            self.assertEqual(m, "codex:gpt-6.2-sol(low)")
            self.assertEqual(
                json.loads(stats.read_text())["usage"],
                dict(input_tokens=123, output_tokens=25),
            )
            self.assertNotIn("private marker", stats.read_text())
            self.assertFalse(Path(run.call_args.kwargs["cwd"]).exists())
            run.assert_called_once()

    def test_no_resend_or_tool_use(self):
        self.marker.touch()
        with patch(
            "adapters.codex_sol.subprocess.run",
            side_effect=subprocess.TimeoutExpired("codex", 60),
        ) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                judge(self.client, {})
            run.assert_called_once()
        for event in [
            '{"type":"item.started","item":{"type":"command_execution"}}',
            "{}",
        ]:
            with self.assertRaises(ValueError):
                sol.usage_from_events(event)
