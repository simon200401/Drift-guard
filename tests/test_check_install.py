"""Validate standard install and distinguish bad hooks, mode or MCP paths."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import check_install as check
import install


class CheckInstall(unittest.TestCase):
    def test_standard_vs_moved_or_broken(self):
        with tempfile.TemporaryDirectory() as temp:
            actual, reference = [Path(temp) / name for name in ("actual", "reference")]
            for root in (actual, reference):
                with patch.object(Path, "home", return_value=root):
                    install.install_antigravity(
                        True, False, v2=True, pin_agy_judge=True
                    )
            plugin, expected = actual / check.PLUGIN, reference / check.PLUGIN
            check.check_files(plugin, expected)
            prompts = json.loads((plugin / "plugin.json").read_text())["suggestedPrompts"]
            self.assertLessEqual(len(prompts), 3)
            self.assertTrue(any("状态" in prompt for prompt in prompts))
            for filename in (
                "plugin.json",
                "hooks.json",
                "mcp_config.json",
                "skills/drift-guard/SKILL.md",
            ):
                with self.subTest(filename=filename):
                    path = plugin / filename
                    original = path.read_bytes()
                    path.unlink()
                    with self.assertRaises(check.CheckError):
                        check.check_files(plugin, expected)
                    path.write_text(json.dumps({"invalid": "private test"}))
                    with self.assertRaises(check.CheckError) as caught:
                        check.check_files(plugin, expected)
                    self.assertNotIn("private test", str(caught.exception))
                    path.write_bytes(original)

    def test_empty_home_does_not_install(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch.object(Path, "home", return_value=Path(temp)),
        ):
            with self.assertRaises(check.CheckError):
                check.check()
            self.assertFalse((Path(temp) / check.PLUGIN).exists())
