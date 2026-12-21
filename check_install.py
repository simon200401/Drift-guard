"""Check the standard pinned Antigravity v2 installation without opening a user session."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from core.v2 import PLUGIN_VERSION, AGY_JUDGE_MODEL

ROOT = Path(__file__).resolve().parent
PLUGIN = Path(".gemini/config/plugins/drift-guard")
FLAGS = ["--target", "antigravity", "--v2", "--with-hooks", "--pin-agy-judge"]


class CheckError(Exception):
    pass


def run(command, message, **kwargs):
    try:
        proc = subprocess.run(
            command, text=True, capture_output=True, timeout=20, **kwargs
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError(message) from exc
    if proc.returncode:
        raise CheckError(message)
    return proc.stdout


def check_files(plugin, reference):
    for name, label in [
        ("plugin.json", "版本或插件说明"),
        ("mcp_config.json", "Python、运行目录或裁判设置"),
        ("hooks.json", "Stop 和 PreInvocation 设置"),
        ("skills/drift-guard/SKILL.md", "守护使用指引"),
    ]:
        real = plugin / name
        if not real.is_file():
            raise CheckError(f"缺少 {name}。请检查安装目录。")

        def read(path):
            text = path.read_text(encoding="utf-8")
            return json.loads(text) if name.endswith(".json") else text

        if read(real) != read(reference / name):
            raise CheckError(
                f"{label}与当前标准安装不一致。请使用安装时的目录和 Python 环境，或核对自定义配置。"
            )


def check():
    plugin = Path.home() / PLUGIN
    if not plugin.is_dir():
        raise CheckError("未找到立场守护。请先按快速开始安装。")
    agy = shutil.which("agy")
    if not agy:
        raise CheckError("找不到 agy。请确认当前终端能运行 Antigravity CLI。")
    with tempfile.TemporaryDirectory(prefix="dg-check-") as tmp:
        home = Path(tmp)
        env = dict(
            os.environ,
            HOME=tmp,
            DRIFT_GUARD_HOME=str(home / "guard"),
            PYTHONDONTWRITEBYTECODE="1",
        )
        # Generate a clean reference locally. Never execute commands read from the installed manifest.
        run(
            [sys.executable, "-B", str(ROOT / "install.py"), *FLAGS],
            "无法生成对照配置。请检查解压目录是否完整。",
            env=env,
        )
        check_files(plugin, home / PLUGIN)
        run(
            [agy, "plugin", "validate", str(plugin), "--strict"],
            "插件清单校验失败。请运行 agy plugin validate 检查。",
        )
        listing = run(
            [agy, "--gemini_dir", str(Path.home() / ".gemini"), "plugin", "list"],
            "读取插件启用状态失败。",
        )
        if f"drift-guard (enabled, {PLUGIN_VERSION})" not in listing:
            raise CheckError("未确认当前版本已启用。请查看 agy plugin list 的结果。")
        conf = json.loads((home / PLUGIN / "mcp_config.json").read_text())[
            "mcpServers"
        ]["drift-guard"]
        raw = run(
            [sys.executable, "-B", str(ROOT / "mcp_server.py"), "--v2", "--background"],
            "MCP 启动失败。请检查当前 Python 环境中的依赖。",
            env=dict(env, **conf["env"]),
            cwd=tmp,
            input='{"jsonrpc":"2.0","id":1,"method":"initialize"}\n',
        )
        if (
            json.loads(raw).get("result", {}).get("serverInfo", {}).get("version")
            != PLUGIN_VERSION
        ):
            raise CheckError("MCP 返回了不同版本。请核对运行目录。")


def main():
    try:
        check()
    except CheckError as exc:
        print(f"检查未通过。{exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        print(
            "配置或响应无法读取。请检查安装文件、目录权限和 Python 环境。",
            file=sys.stderr,
        )
        return 1
    print(
        f"Drift-Guard {PLUGIN_VERSION} 已启用，两个 Hook 配置与 MCP 握手通过。裁判配置为 {AGY_JUDGE_MODEL}。"
    )
    print("本次没有请求模型。请在新对话中开启立场守护，下一轮询问审计状态。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
