#!/usr/bin/env python3
"""Self-installer for Drift-Guard inside Gemini CLI and Codex CLI.

An agent inside Gemini CLI or Codex CLI can install and wire Drift-Guard in one command:
  python3 install.py --target gemini [--with-hooks] [--dry-run]
  python3 install.py --target codex  [--with-hooks] [--dry-run]
  python3 install.py --target all    [--with-hooks] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent
MCP_SCRIPT = REPO_ROOT / "mcp_server.py"
SKILL_DIR = REPO_ROOT / "skill"
HOOK_SCRIPT = REPO_ROOT / "adapters" / "hook_runner.py"
PYTHON_BIN = sys.executable


def _hook_cmd(host: str, event: str) -> str:
    return f"{shlex.quote(PYTHON_BIN)} {shlex.quote(str(HOOK_SCRIPT))} --host {host} --event {event}"


def _find_cli(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    nvm_dir = Path.home() / ".nvm/versions/node"
    if nvm_dir.exists():
        for ver in sorted(nvm_dir.iterdir(), reverse=True):
            p = ver / "bin" / name
            if p.exists():
                return str(p)
    return None


def _run(cmd: list[str], dry_run: bool) -> None:
    printable = " ".join(cmd)
    if dry_run:
        print(f"  [dry-run] $ {printable}")
        return
    env = os.environ.copy()
    bin_dir = str(Path(cmd[0]).parent)
    env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
    print(f"  $ {printable}")
    proc = subprocess.run(cmd, text=True, capture_output=True, stdin=subprocess.DEVNULL, env=env, timeout=30)
    if proc.returncode != 0:
        print(f"  [warn] exit={proc.returncode}: {(proc.stderr or proc.stdout).strip()[:300]}")
    elif proc.stdout.strip():
        print(f"  {proc.stdout.strip()[:240]}")


def _merge_json_hooks(settings_path: Path, new_hooks: dict[str, Any], dry_run: bool) -> None:
    data: dict[str, Any] = {}
    if settings_path.exists():
        data = json.loads(settings_path.read_text(encoding="utf-8"))
    hooks = data.setdefault("hooks", {})
    for event_name, entries in new_hooks.items():
        existing = hooks.setdefault(event_name, [])
        # Remove previous drift-guard entries idempotently
        filtered = [
            e for e in existing
            if "drift-guard" not in json.dumps(e, ensure_ascii=False)
        ]
        filtered.extend(entries)
        hooks[event_name] = filtered

    if dry_run:
        print(f"  [dry-run] would update hooks in {settings_path}")
        return
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"  updated hooks in {settings_path}")


def install_gemini(with_hooks: bool, dry_run: bool) -> None:
    print("\n=== Installing Drift-Guard for Gemini CLI ===")
    cli = _find_cli("gemini")
    if not cli:
        print("  [skip] `gemini` CLI not found in PATH or ~/.nvm.")
        return

    # 1. Register Stdio MCP Server globally (user scope)
    _run([cli, "mcp", "add", "-s", "user", "drift-guard", PYTHON_BIN, str(MCP_SCRIPT)], dry_run)
    # 2. Link Agent Skill globally (non-interactive --consent)
    _run([cli, "skills", "link", "--scope", "user", "--consent", str(SKILL_DIR)], dry_run)

    # 3. Optional Lifecycle Hooks (BeforeAgent + AfterAgent)
    if with_hooks:
        gemini_hooks = {
            "BeforeAgent": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "name": "drift-guard-before",
                            "type": "command",
                            "command": _hook_cmd("gemini", "before"),
                            "timeout": 5000,
                        }
                    ],
                }
            ],
            "AfterAgent": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "name": "drift-guard-after",
                            "type": "command",
                            "command": _hook_cmd("gemini", "after"),
                            "timeout": 45000,
                        }
                    ],
                }
            ],
        }
        _merge_json_hooks(Path.home() / ".gemini/settings.json", gemini_hooks, dry_run)


def install_codex(with_hooks: bool, dry_run: bool) -> None:
    print("\n=== Installing Drift-Guard for Codex CLI ===")
    cli = _find_cli("codex")
    if not cli:
        print("  [skip] `codex` CLI not found in PATH or ~/.nvm.")
        return

    # 1. Register Stdio MCP Server
    _run([cli, "mcp", "add", "drift-guard", "--", PYTHON_BIN, str(MCP_SCRIPT)], dry_run)

    # 2. Install Agent Skill into ~/.codex/skills/drift-guard
    target_skill_dir = Path.home() / ".codex/skills/drift-guard"
    if dry_run:
        print(f"  [dry-run] would install skill -> {target_skill_dir / 'SKILL.md'}")
    else:
        target_skill_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SKILL_DIR / "SKILL.md", target_skill_dir / "SKILL.md")
        print(f"  installed skill -> {target_skill_dir / 'SKILL.md'}")

    # 3. Optional Lifecycle Hook (Stop event in ~/.codex/hooks.json)
    if with_hooks:
        codex_hooks = {
            "Stop": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "name": "drift-guard-stop",
                            "type": "command",
                            "command": _hook_cmd("codex", "after"),
                            "timeout": 45000,
                        }
                    ],
                }
            ]
        }
        _merge_json_hooks(Path.home() / ".codex/hooks.json", codex_hooks, dry_run)
        print("  [note] In Codex CLI, run `/hooks` once to trust the newly added hook.")


def install_antigravity(with_hooks: bool, dry_run: bool) -> None:
    print("\n=== Installing Drift-Guard Plugin for Antigravity ===")
    plugin_dir = Path.home() / ".gemini/config/plugins/drift-guard"
    manifest = {
        "name": "drift-guard",
        "displayName": "Drift-Guard（立场守护）",
        "description": (
            "External drift & stance governor for convergent planning, product design, and decision discussions — "
            "keeps AI anchored on the task essence and reasoned judgments without suppressing legitimate deep dives."
        ),
        "version": "0.2.0",
        "suggestedPrompts": [
            "开启立场守护，帮我规划一个两周内落地的方案（先锁定核心目标和约束）",
            "查看当前对话的外部目标与立场账本，检查我们有没有跑偏或打转",
            "把刚才聊到的次要体验想法记入备忘，拉回核心主线继续推进",
        ],
    }
    mcp_cfg = {"mcpServers": {"drift-guard": {"command": PYTHON_BIN, "args": [str(MCP_SCRIPT)]}}}
    hooks_cfg = {
        "drift-guard-governor": {
            "PreInvocation": [
                {
                    "type": "command",
                    "command": _hook_cmd("antigravity", "pre_invocation"),
                    "timeout": 5,
                }
            ],
            "Stop": [
                {
                    "type": "command",
                    "command": _hook_cmd("antigravity", "stop"),
                    "timeout": 10,
                }
            ],
        }
    }
    if dry_run:
        print(f"  [dry-run] would create Antigravity plugin bundle -> {plugin_dir}")
        return
    (plugin_dir / "skills/drift-guard").mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (plugin_dir / "mcp_config.json").write_text(json.dumps(mcp_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if with_hooks:
        (plugin_dir / "hooks.json").write_text(json.dumps(hooks_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    shutil.copy2(SKILL_DIR / "SKILL.md", plugin_dir / "skills/drift-guard/SKILL.md")
    print(f"  installed Antigravity plugin -> {plugin_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Install Drift-Guard into Gemini CLI, Codex CLI, and/or Antigravity")
    parser.add_argument("--target", choices=["gemini", "codex", "antigravity", "all"], default="all")
    parser.add_argument("--with-hooks", action="store_true", help="Also wire lifecycle hooks (BeforeAgent/AfterAgent/Stop/PreInvocation)")
    parser.add_argument("--dry-run", action="store_true", help="Preview exact commands & file writes without applying")
    args = parser.parse_args()

    if args.target in {"gemini", "all"}:
        install_gemini(args.with_hooks, args.dry_run)
    if args.target in {"codex", "all"}:
        install_codex(args.with_hooks, args.dry_run)
    if args.target in {"antigravity", "all"}:
        install_antigravity(args.with_hooks, args.dry_run)

    print(
        "\nDone!\n"
        "  • Zero-config mode (Antigravity): works out of the box using parallel `flash` judge subagent + 1-line status bar (~6-8s post-reply).\n"
        "  • Zero-latency invisible mode (Recommended): add 1 line `GEMINI_API_KEY=...` (or `OPENAI_API_KEY=...`) in `~/.drift-guard/.env` -> <30ms detached background audit with zero extra bubbles."
    )


if __name__ == "__main__":
    main()
