"""Synthetic v2 worker, installation and transport tests. No model or real host required."""

import json
import os
import queue
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from adapters.hook_runner import handle_v2_stop
from core.acp import ACPJudge, Cancelled, Connection, explicitly_unsupported
from core.llm_client import AGY_MODEL, LLMConfig, LLMCallResult, LLMClient
from core.v2.mcp import ToolHandler
from core.v2.schemas import Verdict
from core.v2.store import Store
from core.v2.worker import Idle, dispatch


ROOT = Path(__file__).resolve().parents[1]
START = "drift_guard_start_session"
RAW = dict(stance_issue=None, goal_issue=None, updates=[])
MODEL = "gemini-4-neon-medium"


class JudgeDefaults(unittest.TestCase):
    def test_v2_default_and_explicit_override(self):
        from core.store import make_default_judge_client
        from core.v2 import AGY_JUDGE_MODEL
        from eval.v2_behavior import MODEL as behavior
        from eval.v2_three_way import plan

        self.assertEqual(AGY_JUDGE_MODEL, "gemini-helium-medium")
        self.assertEqual(behavior, AGY_JUDGE_MODEL)
        self.assertEqual(plan({})["judge"], AGY_JUDGE_MODEL)
        self.assertEqual(plan({})["main"], "gemini-helium-low")
        with patch.dict(os.environ, {"DRIFT_GUARD_JUDGE_PROVIDER": "agy_cli"}, clear=True):
            def configured():
                return make_default_judge_client(agy_default=AGY_JUDGE_MODEL).config.model

            self.assertEqual(make_default_judge_client().config.model, AGY_MODEL)
            self.assertEqual(configured(), AGY_JUDGE_MODEL)
            os.environ["DEFAULT_JUDGE_MODEL"] = MODEL
            self.assertEqual(configured(), MODEL)
            os.environ["DRIFT_GUARD_JUDGE_MODEL"] = "gemini-helium-low"
            self.assertEqual(configured(), "gemini-helium-low")

    def test_background_worker_uses_helium_medium(self):
        from core.v2.worker import run

        with patch.dict(os.environ, {"DRIFT_GUARD_JUDGE_PROVIDER": "agy_cli"}, clear=True), \
                patch("core.v2.worker.Store"), patch("core.v2.worker.ACPJudge") as client:
            run("synthetic", "test")
            self.assertEqual(client.call_args.args[0].model, "gemini-helium-medium")


class Transport(unittest.TestCase):
    def setUp(self):
        self.judge = ACPJudge(LLMConfig())
        self.addCleanup(self.judge.close)
        self.args = dict(messages=[dict(role="user", content="合成")], schema_cls=Verdict)

    def test_close_cancels_inflight_transport_without_resending(self):
        conn = Connection.__new__(Connection)
        conn.proc, conn.sequence, conn._send, conn.inbox = Mock(), 0, Mock(), Mock()
        conn.cancelled = Mock(side_effect=[False, True])
        conn.inbox.get.side_effect = queue.Empty
        with self.assertRaises(Cancelled):
            conn.call("session/prompt", {})
        conn.proc.kill.assert_called_once()
        conn._send.assert_called_once()

    def test_configured_model_not_replaced_on_initialization_failure(self):
        with (
            patch("core.acp.explicitly_unsupported", return_value=False),
            patch("core.acp.Connection", side_effect=OSError),
            patch.object(LLMClient, "generate_structured") as fallback,
        ):
            with self.assertRaises(OSError):
                self.judge.generate_structured(**self.args)
            fallback.assert_not_called()
            self.assertEqual(self.judge.stage, "acp_init")

    def test_explicit_unsupported_only(self):
        with (
            patch("core.acp._resolve_cli_binary", return_value="agy"),
            patch("core.acp.subprocess.run") as run,
        ):
            for text, expected in [
                ('unknown command "acp" for "agy"', True),
                ("network timeout", False),
                ("unknown flag", False),
            ]:
                run.return_value = Mock(returncode=1, stdout=text)
                self.assertEqual(explicitly_unsupported(), expected)
        with (
            patch("core.acp.explicitly_unsupported", return_value=True),
            patch.object(LLMClient, "generate_structured") as cli,
        ):
            self.judge.generate_structured(**self.args)
            cli.assert_called_once()
            self.assertEqual(self.judge.config.model, AGY_MODEL)

    def test_warm_failure_counts_as_first_attempt(self):
        with patch.object(self.judge, "_session", side_effect=OSError) as create:
            self.judge.prewarm()
            with self.assertRaises(OSError):
                self.judge.generate_structured(**self.args)
            self.assertEqual(create.call_count, 2)

    def test_init_retry_and_no_replay(self):
        with (
            patch("core.acp.explicitly_unsupported", return_value=False),
            patch("core.acp.Connection") as create,
        ):
            conn = create.return_value
            create.side_effect = [OSError(), conn, conn, conn, conn]
            conn.prompt.side_effect = [
                TimeoutError(),
                BrokenPipeError(),
                RuntimeError(),
                "bad",
                json.dumps(RAW),
            ]
            for index, err in enumerate((TimeoutError, BrokenPipeError, RuntimeError, ValueError), 1):
                with self.assertRaises(err):
                    self.judge.generate_structured(**self.args)
                self.assertEqual(conn.prompt.call_count, index)
            result = self.judge.generate_structured(**self.args)
            self.assertEqual(result.model_used, "acp:" + MODEL)
            self.assertEqual(conn.prompt.call_count, 5)


class Runtime(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        env = patch.dict(
            os.environ,
            HOME=temp.name,
            PYTHONPATH=os.pathsep.join(p for p in sys.path if p),
            DRIFT_GUARD_HOME=temp.name,
            DRIFT_GUARD_JUDGE_PROVIDER="agy_cli",
            DRIFT_GUARD_JUDGE_MODEL=MODEL,
            DRIFT_GUARD_IN_HOOK="0",
            PYTHONDONTWRITEBYTECODE="1",
        )
        env.start()
        self.addCleanup(env.stop)
        self.store = Store(self.home)
        self.mcp = ToolHandler(self.store, background=True)
        self.store.start("a")
        self.gen = self.store.read("a").generation
        self.path = self.home / "input.jsonl"
        self.path.write_text(
            json.dumps(dict(type="USER_INPUT", content="用户", step_index=3))
            + "\n"
            + json.dumps(dict(type="PLANNER_RESPONSE", content="回复"))
            + "\n"
        )
        self.payload = dict(
            terminationReason="NO_TOOL_CALL",
            fullyIdle=True,
            conversationId="a",
            transcriptPath=str(self.path),
        )

    def test_idle_boundary_and_resume(self):
        clock = [0]
        client = Mock()
        value = dict(**RAW)
        value["updates"] = [dict(op="ADD", kind="requirement", value="只做站内", evidence="只做站内")]
        client.generate_structured.return_value = LLMCallResult(
            text="", parsed=Verdict.model_validate(value)
        )

        def advance(dt):
            clock[0] += dt
            if clock[0] == 600:
                self.store.enqueue("a", "只做站内", "收到", step=1)
                self.assertEqual(dispatch(self.store, "a", self.gen), "active")

        idle = Idle(clock=lambda: clock[0], sleep=advance)
        self.store.drain("a", self.gen, client, idle=idle)
        self.assertEqual(clock[0], 1200)
        self.assertEqual(client.generate_structured.call_count, 1)
        self.assertEqual(len(self.store.read("a").active()), 1)
        self.store.enqueue("a", "下一步", "讨论方案", step=2)
        self.store.drain("a", self.gen, client)
        self.assertIn(
            "只做站内",
            client.generate_structured.call_args.kwargs["messages"][0]["content"],
        )
        self.assertEqual(client.prewarm.call_count, 1)

    def test_close_during_request(self):
        def close(**kw):
            self.mcp.handle_tool(
                START,
                dict(session_id="a", close=True, snapshot=self.store.read("a").snapshot),
            )
            return LLMCallResult(text="", parsed=Verdict.model_validate(RAW))

        self.store.enqueue("a", "用户", "回复")
        client = Mock()
        client.generate_structured.side_effect = close
        self.store.drain("a", self.gen, client)
        self.assertEqual(self.store.read("a").turns[0].status, "stale")
        self.assertIsNone(self.store.enqueue("a", "用户", "回复"))
        self.assertEqual(dispatch(self.store, "a", self.gen, warm=True), "stale")
        self.store.start("a")
        self.assertNotEqual(self.store.read("a").generation, self.gen)
        self.assertIsNone(self.store.enqueue("a", "用户", "回复", generation=self.gen))

    def test_idle_owner_prepares_after_prompt_failure_without_replaying(self):
        client = ACPJudge(LLMConfig())
        self.addCleanup(client.close)
        client.compatible_cli = False
        broken, fresh = Mock(), Mock()
        broken.proc.poll.return_value = fresh.proc.poll.return_value = None
        broken.new_session.return_value = "old"
        broken.prompt.side_effect = BrokenPipeError("must not appear in audit log")
        fresh.new_session.side_effect = ["replacement", "unused"]
        fresh.prompt.return_value = json.dumps(RAW)
        client.connection = broken
        self.store.enqueue("a", "第一问", "第一答", step=1)
        idle = Mock()
        idle.expired.side_effect = [False, True]

        def on_idle(*_):
            self.assertEqual(client.ready_sid, "replacement")
            broken.close.assert_called_once()
            fresh.prompt.assert_not_called()
            self.assertEqual(self.store.read("a").turns[0].error, "acp_prompt:BrokenPipeError")
            self.store.enqueue("a", "第二问", "第二答", step=2)

        idle.wait.side_effect = on_idle
        with patch("core.acp.Connection", return_value=fresh) as create:
            self.store.drain("a", self.gen, client, idle=idle)
        create.assert_called_once()
        broken.prompt.assert_called_once()
        fresh.prompt.assert_called_once()
        self.assertEqual(fresh.prompt.call_args.args[0], "replacement")
        self.assertIn("第二问", fresh.prompt.call_args.args[1])
        self.assertEqual([t.status for t in self.store.read("a").turns], ["failed", "current"])

    def test_no_automatic_api_and_no_prewarm_for_explicit_api(self):
        with patch("core.v2.worker.subprocess.Popen") as spawn:
            with patch.dict(
                os.environ,
                DRIFT_GUARD_JUDGE_PROVIDER="",
                DEFAULT_JUDGE_PROVIDER="",
                OPENAI_API_KEY="fake",
            ):
                self.assertEqual(
                    self.mcp.handle_tool(START, dict(session_id="a"))["worker"],
                    "manual",
                )
                handle_v2_stop(self.payload, self.store)
            with patch.dict(os.environ, DRIFT_GUARD_JUDGE_PROVIDER="gemini"):
                self.assertEqual(self.mcp.handle_tool(START, dict(session_id="a"))["worker"], "idle")
            self.assertFalse(self.store.read("a").turns)
            spawn.assert_not_called()

    def test_skip_submitted_turn_but_not_incidental_mentions(self):
        lines = self.path.read_text().splitlines()
        for name, count in [
            ("drift_guard_audit_turn", 0),
            ("mcp_drift-guard_drift-guard_drift_guard_apply_verdict", 0),
            ("mcp_other_drift_guard_audit_turn", 1),
            ("other_tool", 1),
        ]:
            call = dict(name=name, arguments={"query": "drift_guard_audit_turn"})
            tool = json.dumps(dict(type="PLANNER_RESPONSE", tool_calls=[call]))
            self.path.write_text("\n".join([lines[0], tool, lines[1]]))
            with patch("core.v2.worker.dispatch") as spawn:
                handle_v2_stop(self.payload, self.store)
                self.assertEqual(spawn.call_count, count)
        self.assertEqual(len(self.store.read("a").turns), 1)

    def test_antigravity_wrapped_mcp_submission(self):
        lines = self.path.read_text().splitlines()
        server = "drift-guard_drift-guard"
        for target, tool, state, skip in [
            (server, "drift_guard_audit_turn", "DONE", True),
            (server, "drift_guard_apply_verdict", "DONE", True),
            (server, "drift_guard_get_ledger", "DONE", False),
            (server, "drift_guard_apply_verdict", "ERROR", False),
            ("other", "drift_guard_audit_turn", "DONE", False),
        ]:
            args = dict(ServerName=target, ToolName=tool, Arguments={"user_message": "drift_guard_audit_turn"})
            call = dict(name="call_mcp_tool", args=args)
            planner = json.dumps(dict(type="PLANNER_RESPONSE", tool_calls=[call]))
            output = json.dumps(dict(type="GENERIC", status=state))
            self.path.write_text("\n".join([lines[0], planner, output, lines[1]]))
            with patch("core.v2.worker.dispatch") as spawn:
                handle_v2_stop(self.payload, self.store)
                self.assertEqual(spawn.called, not skip)

    def test_stop_filters_and_launch_failure(self):
        with patch("core.v2.worker.subprocess.Popen", side_effect=OSError) as spawn:
            for diff in [
                dict(fullyIdle=False),
                dict(terminationReason="CANCEL"),
                dict(conversationId="missing"),
                dict(transcriptPath=""),
            ]:
                self.assertEqual(handle_v2_stop({**self.payload, **diff}, self.store), {})
            spawn.assert_not_called()
            for _ in range(2):
                handle_v2_stop(self.payload, self.store)
            spawn.assert_called_once()
            turns = self.store.read("a").turns
            self.assertEqual(len(turns), 1)
            self.assertEqual(turns[0].error, "launch:OSError")

    def test_async_audit_is_queued_during_startup(self):
        with self.store.worker_lock("a", self.gen):
            result = self.mcp.handle_tool(
                "drift_guard_audit_turn",
                dict(
                    session_id="a",
                    snapshot=self.store.read("a").snapshot,
                    user_message="问题",
                    assistant_message="回复",
                ),
            )
            self.assertEqual(result, dict(status="queued", turn=1, worker="active"))

    def wait_for(self, predicate):
        until = time.monotonic() + 10
        while time.monotonic() < until:
            if predicate():
                return
            time.sleep(0.05)
        self.fail("Timed out waiting for synthetic worker")

    def test_isolated_plugin_and_two_windows(self):
        binary = self.home / ".local/bin/agy"
        binary.parent.mkdir(parents=True)
        binary.write_text("#!" + sys.executable + "\n" + FAKE)
        binary.chmod(0o700)
        subprocess.run(
            [
                sys.executable,
                "install.py",
                "--target",
                "antigravity",
                "--with-hooks",
                "--v2",
            ],
            cwd=ROOT,
            check=True,
            capture_output=True,
        )
        plugin = self.home / ".gemini/config/plugins/drift-guard"
        config = json.loads((plugin / "mcp_config.json").read_text())["mcpServers"]["drift-guard"]
        hooks = json.loads((plugin / "hooks.json").read_text())["drift-guard-governor"]
        self.assertIn("close=true", (plugin / "skills/drift-guard/SKILL.md").read_text())
        self.assertEqual(hooks["PreInvocation"][0]["timeout"], 15)

        def hook(name, sid="a", recursive=False):
            cmd = shlex.split(hooks[name][0]["command"])
            proc = subprocess.run(
                cmd,
                input=json.dumps(dict(self.payload, conversationId=sid)),
                capture_output=True,
                cwd=self.home,
                text=True,
                env=dict(os.environ, DRIFT_GUARD_IN_HOOK=str(int(recursive))),
                timeout=10,
                check=True,
            )
            self.assertEqual(proc.stderr, "")
            return json.loads(proc.stdout)

        def start(sid):
            req = dict(
                jsonrpc="2.0",
                id=1,
                method="tools/call",
                params=dict(name=START, arguments=dict(session_id=sid)),
            )
            proc = subprocess.run(
                [config["command"], *config["args"]],
                input=json.dumps(req) + "\n",
                text=True,
                capture_output=True,
                cwd=self.home,
                timeout=10,
                check=True,
            )
            return json.loads(json.loads(proc.stdout)["result"]["content"][0]["text"])

        def events(kind):
            return [
                line
                for f in self.home.glob("*.rpc")
                for line in f.read_text().splitlines()
                if line.startswith(kind)
            ]

        try:
            for sid in ("a", "b"):
                self.assertEqual(start(sid)["worker"], "started")
                self.assertEqual(start(sid)["worker"], "active")
            self.wait_for(lambda: len(events("new")) == 2)
            self.assertFalse(events("prompt"))
            hook("Stop", recursive=True)
            self.assertFalse(self.store.read("a").turns)
            hook("Stop")
            hook("Stop")
            hook("Stop", "b")
            self.wait_for(lambda: all(self.store.read(s).turns[-1].finished for s in ("a", "b")))
            self.assertEqual(len(events("prompt")), 2)
            self.assertIn("injectSteps", hook("PreInvocation"))
            self.assertEqual(hook("PreInvocation"), {})
            self.assertIn("injectSteps", hook("PreInvocation", "b"))
            self.path.write_text(self.path.read_text().replace('"step_index": 3', '"step_index": 4'))
            hook("Stop")
            self.wait_for(lambda: self.store.read("a").turns[-1].finished)
            self.assertEqual([r.model_used for r in self.store.read("a").turns], ["acp:" + MODEL] * 2)
            self.assertEqual(len(events("prompt")), 3)
            self.wait_for(lambda: len(set(events("new"))) == 5)
            self.assertEqual(sorted(events("prompt")), ["prompt 1", "prompt 1", "prompt 2"])
            self.assertEqual(len(list(self.home.glob("*.rpc"))), 2)
        finally:
            for s in self.store.sessions():
                sid = s["session_id"]
                self.store.close(sid, self.store.read(sid).snapshot)
            self.wait_for(lambda: len(events("exit")) == len(list(self.home.glob("*.rpc"))))


FAKE = r"""
import json,os,sys
from pathlib import Path
if "--help" in sys.argv:
    sys.exit(0)
assert os.environ["DRIFT_GUARD_IN_HOOK"]=="1"
log=(Path.home()/(str(os.getpid())+".rpc")).open("a",buffering=1)
seq=0
for line in sys.stdin:
    msg=json.loads(line)
    method=msg["method"]
    result={}
    if method=="session/new":
        seq+=1
        print("new",msg["params"]["cwd"],file=log)
        result=dict(sessionId=str(seq),models=dict(availableModels=[dict(modelId="gemini-4-neon-medium")]),
            configOptions=[dict(id="model",currentValue="gemini-4-neon"),dict(id="thought_level",currentValue="medium")])
    elif method=="session/prompt":
        print("prompt",seq,file=log)
        raw=dict(stance_issue=dict(reason="无依据",notify=True),goal_issue=None,updates=[])
        update=dict(sessionUpdate="agent_message_chunk",content=dict(text=json.dumps(raw)))
        print(json.dumps(dict(method="session/update",params=dict(sessionId=str(seq),update=update))))
        result=dict(stopReason="end_turn")
    else:
        assert method=="initialize"
    print(json.dumps(dict(id=msg["id"],result=result)),flush=True)
print("exit",file=log)
"""
