"""Isolated bundle upgrade, hook isolation and rollback. No network or Judge calls."""

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import install
from core.store import SessionStore
from core.v2 import AGY_JUDGE_MODEL, PLUGIN_VERSION
from core.v2.store import Store
from mcp_server import DriftGuardMCPServer


def files(folder):
    return {
        p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()
    }


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="dg release ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.config = self.home / ".gemini/config"
        self.path = self.config / "plugins/drift-guard"
        self.data = self.home / ".drift-guard"
        self.data.mkdir()
        self.original = b"DRIFT_GUARD_JUDGE_PROVIDER=agy_cli\nDRIFT_GUARD_JUDGE_MODEL=gemini-4-neon-medium\n"
        (self.data / ".env").write_bytes(self.original)
        self.enter = patch.dict(
            os.environ,
            HOME=tmp.name,
            DRIFT_GUARD_HOME=str(self.data),
            DRIFT_GUARD_IN_HOOK="0",
            PYTHONPATH=os.pathsep.join(p for p in sys.path if p),
        )
        self.enter.start()
        self.addCleanup(self.enter.stop)
        self.install("--with-hooks")
        (self.path / "README.md").write_text("preserve this file")
        self.before = files(self.path)
        self.flags = ("--with-hooks", "--v2", "--pin-agy-judge")

    def install(self, *args, ok=True):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(install.REPO_ROOT / "install.py"),
                "--target",
                "antigravity",
                *args,
            ],
            text=True,
            capture_output=True,
            timeout=12,
        )
        self.assertEqual(result.returncode == 0, ok, result.stderr)

    def mcp(self):
        cfg = json.loads((self.path / "mcp_config.json").read_text())["mcpServers"][
            "drift-guard"
        ]
        init = dict(jsonrpc="2.0", id=1, method="initialize")
        reply = subprocess.check_output(
            [cfg["command"], *cfg["args"]],
            input=json.dumps(init) + "\n",
            env=dict(os.environ, **cfg.get("env", {})),
            text=True,
            timeout=8,
        )
        actual = json.loads(reply)["result"]["serverInfo"]["version"]
        self.assertEqual(
            actual, json.loads((self.path / "plugin.json").read_text())["version"]
        )
        return actual, cfg

    def hook(self):
        hook = json.loads((self.path / "hooks.json").read_text())[
            "drift-guard-governor"
        ]["PreInvocation"][0]
        raw = subprocess.check_output(
            shlex.split(hook["command"]),
            text=True,
            input=json.dumps(dict(conversationId="same", invocationNum=0)),
            timeout=8,
        )
        return json.loads(raw)

    def test_upgrade_same_conversation_and_restore(self):
        self.assertEqual(self.mcp()[0], "0.2.0")
        legacy = SessionStore(self.data / "sessions")
        DriftGuardMCPServer(store=legacy).handle_tool(
            "drift_guard_start_session", dict(session_id="same", core_purpose="历史")
        )
        eng = legacy.load("same")
        eng.pending_anchor_prompt = "请复核上一轮的判断变化，原协议"
        legacy.save("same", eng)
        old = files(legacy.sessions_dir)
        self.install(*self.flags, "--dry-run")
        self.assertEqual(files(self.path), self.before)
        self.install(*self.flags)
        version, cfg = self.mcp()
        self.assertEqual(version, PLUGIN_VERSION)
        self.assertEqual(
            cfg["env"],
            dict(
                DRIFT_GUARD_JUDGE_PROVIDER="agy_cli",
                DRIFT_GUARD_JUDGE_MODEL=AGY_JUDGE_MODEL,
                DRIFT_GUARD_SOURCE_MEMORY="1",
            ),
        )
        for entries in json.loads((self.path / "hooks.json").read_text())[
            "drift-guard-governor"
        ].values():
            self.assertIn(
                "DRIFT_GUARD_JUDGE_MODEL=" + AGY_JUDGE_MODEL,
                shlex.split(entries[0]["command"]),
            )
        store = Store(self.data)
        snapshot = store.start("same")["snapshot"]
        self.assertEqual(self.hook(), {})
        store.apply(
            "same",
            snapshot,
            "比较",
            "已定案",
            dict(
                updates=[],
                stance_issue=None,
                goal_issue=dict(reason="未经授权", notify=True),
            ),
        )
        v2 = files(store.files.sessions_dir)
        self.assertEqual(files(legacy.sessions_dir), old)
        (backup,) = (self.config / "drift-guard-backups").glob("bundle-*")
        self.install("--restore-plugin", backup.name)
        self.assertEqual(files(self.path), self.before)
        self.assertEqual(self.mcp()[0], "0.2.0")
        self.assertIn("原协议", str(self.hook()))
        self.assertEqual(self.hook(), {})
        self.assertEqual(files(store.files.sessions_dir), v2)
        self.assertEqual((self.data / ".env").read_bytes(), self.original)
        self.install(*self.flags)
        self.assertIn("未经授权", str(self.hook()))
        self.assertEqual(self.hook(), {})

    def test_failed_rename_restores_old_plugin(self):
        staged = self.config / "staged"
        staged.mkdir()
        (staged / "plugin.json").write_text('{"name":"drift-guard"}')
        rename = Path.rename

        def fail_second(src, dst):
            if src == staged:
                raise OSError("interrupted swap")
            return rename(src, dst)

        with patch.object(Path, "rename", fail_second), self.assertRaises(OSError):
            install._swap_plugin(self.path, staged)
        self.assertEqual(files(self.path), self.before)

    def test_installed_v2_reads_original_evidence_without_rewriting_legacy_ledger(self):
        # Simulate a pre-upgrade summary that exceeded the actual user evidence.
        with patch.dict(os.environ, DRIFT_GUARD_SOURCE_MEMORY="0"):
            store = Store(self.data)
            snap = store.start("test")["snapshot"]
            store.apply("test", snap, "周四发货，普通快递。", "记录了", {
                "goal_issue": None, "stance_issue": None,
                "updates": [{"op": "ADD", "kind": "requirement", "value": "周四送达",
                             "evidence": "周四发货"}],
            })
        before = files(store.files.sessions_dir)
        packet = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "drift_guard_get_ledger",
                                        "arguments": {"session_id": "test"}}})
        for args in (self.flags[:2], self.flags):
            with self.subTest(args=args):
                self.install(*args)
                _, cfg = self.mcp()
                self.assertEqual(cfg["env"]["DRIFT_GUARD_SOURCE_MEMORY"], "1")
                hooks = json.loads((self.path / "hooks.json").read_text())["drift-guard-governor"]
                for entries in hooks.values():
                    self.assertIn("DRIFT_GUARD_SOURCE_MEMORY=1", shlex.split(entries[0]["command"]))
                msg = subprocess.check_output(
                    [cfg["command"], *cfg["args"]], input=packet + "\n",
                    env=dict(os.environ, **cfg["env"]), text=True, timeout=10)
                payload = json.loads(json.loads(msg)["result"]["content"][0]["text"])
                item, = payload["memory"].values()
                self.assertEqual(item["value"], "周四发货，普通快递。")
                self.assertNotIn("送达", msg)
                self.assertEqual(files(store.files.sessions_dir), before)

    def test_legacy_install_does_not_keep_v2_hooks(self):
        self.install(*self.flags)
        self.install()
        self.assertFalse((self.path / "hooks.json").exists())
        version, cfg = self.mcp()
        self.assertEqual(version, "0.2.0")
        self.assertNotIn("env", cfg)
        self.assertNotIn("--v2", cfg["args"])

    def test_bad_options_leave_active_bundle_untouched(self):
        self.install("--restore-plugin", "bundle-../bad", ok=False)
        self.install("--pin-agy-judge", ok=False)
        self.install("--v2", ok=False)
        self.assertEqual(files(self.path), self.before)
