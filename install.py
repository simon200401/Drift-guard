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
import tempfile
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


def _swap_plugin(plugin: Path, incoming: Path) -> None:
    """Swap complete bundles on the same filesystem, retaining the previous one."""
    if plugin.is_symlink() or incoming.is_symlink() or not incoming.is_dir():
        raise ValueError("Expected a regular plugin directory")
    if json.loads((incoming / "plugin.json").read_text())["name"] != "drift-guard":
        raise ValueError("Unexpected plugin name")
    plugin.parent.mkdir(parents=True, exist_ok=True)
    backup = None
    if plugin.exists():
        if not plugin.is_dir():
            raise ValueError("Unexpected plugin path")
        root = plugin.parent.parent / "drift-guard-backups"
        root.mkdir(mode=0o700, exist_ok=True)
        backup = Path(tempfile.mkdtemp(prefix="bundle-", dir=root)) / plugin.name
        plugin.rename(backup)
    try:
        incoming.rename(plugin)
    except BaseException:
        if backup is not None and not plugin.exists():
            backup.rename(plugin)
        raise
    if backup is not None:
        print(f"  Prior bundle saved to {backup}")
        print(f"  Restore with --target antigravity --restore-plugin {backup.parent.name}")


def restore_antigravity(tag: str, dry_run: bool) -> None:
    if not tag.startswith("bundle-") or Path(tag).name != tag:
        raise ValueError("Use the backup name printed by the installer")
    config = Path.home() / ".gemini/config"
    bundle = config / "drift-guard-backups" / tag
    old = bundle / "drift-guard"
    if bundle.is_symlink() or old.is_symlink() or not (old / "plugin.json").is_file():
        raise ValueError("Unknown or already restored backup")
    plugin = config / "plugins/drift-guard"
    if dry_run:
        print(f"  [dry-run] restore {old} -> {plugin}")
        return
    _swap_plugin(plugin, old)


def install_antigravity(
    with_hooks: bool, dry_run: bool, *, v2: bool = False, pin_agy_judge: bool = False
) -> None:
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
    flags = ["--v2", "--background"] if v2 else []
    hook_flag = " --v2" if v2 else ""
    skill_dir = REPO_ROOT / "skill-v2" if v2 else SKILL_DIR
    if v2:
        from core.v2 import AGY_JUDGE_MODEL, PLUGIN_VERSION

        manifest.update(version=PLUGIN_VERSION, description="在开放讨论、产品规划和方案决策中守护独立判断与讨论目标。",
                        suggestedPrompts=["为本次讨论开启立场守护", "查看守护状态与当前账本，有没有审计失败？", "停止本次对话的立场守护，保留账本"])
    mcp_cfg = {"mcpServers": {"drift-guard": {"command": PYTHON_BIN, "args": [str(MCP_SCRIPT), *flags]}}}
    hooks_cfg = {
        "drift-guard-governor": {
            "PreInvocation": [
                {
                    "type": "command",
                    "command": _hook_cmd("antigravity", "pre_invocation") + hook_flag,
                    "timeout": 15 if v2 else 5,
                }
            ],
            "Stop": [
                {
                    "type": "command",
                    "command": _hook_cmd("antigravity", "stop") + hook_flag,
                    "timeout": 10,
                }
            ],
        }
    }
    if pin_agy_judge and (not v2 or not with_hooks):
        raise ValueError("A pinned Judge requires Antigravity v2 with hooks")
    if v2:
        # One setting for MCP and both hooks; the worker inherits it. Direct
        # protocol users and historical evaluations keep their previous defaults.
        env = {"DRIFT_GUARD_SOURCE_MEMORY": "1"}
        if pin_agy_judge:
            env.update(DRIFT_GUARD_JUDGE_PROVIDER="agy_cli", DRIFT_GUARD_JUDGE_MODEL=AGY_JUDGE_MODEL)
            print(f"  Plugin only: agy_cli / {AGY_JUDGE_MODEL} overrides inherited Judge settings.")
        mcp_cfg["mcpServers"]["drift-guard"]["env"] = env
        prefix = shlex.join(["env", *(f"{k}={v}" for k, v in env.items())])
        for entries in hooks_cfg["drift-guard-governor"].values():
            for entry in entries:
                entry["command"] = prefix + " " + entry["command"]
    # Reinstalling the legacy protocol must not leave a v2 Stop hook behind.
    prior = plugin_dir / "mcp_config.json"
    replace_bundle = v2
    if not v2 and prior.is_file():
        old = json.loads(prior.read_text(encoding="utf-8"))
        replace_bundle = "--v2" in old.get("mcpServers", {}).get("drift-guard", {}).get("args", [])
    if dry_run:
        if v2:
            print(f"  [dry-run] MCP --v2 --background, PreInvocation / Stop --v2, {skill_dir}")
        if replace_bundle and plugin_dir.exists():
            print("  [dry-run] prior plugin will be saved outside the plugins directory")
        print(f"  [dry-run] would create Antigravity plugin bundle -> {plugin_dir}")
        return

    def write_bundle(folder: Path) -> None:
        (folder / "skills/drift-guard").mkdir(parents=True, exist_ok=True)
        files = {"plugin.json": manifest, "mcp_config.json": mcp_cfg}
        if with_hooks:
            files["hooks.json"] = hooks_cfg
        for filename, data in files.items():
            (folder / filename).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        shutil.copy2(skill_dir / "SKILL.md", folder / "skills/drift-guard/SKILL.md")

    if replace_bundle:
        config = plugin_dir.parent.parent
        config.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=config, prefix=".dg-stage-") as stage:
            candidate = Path(stage) / plugin_dir.name
            write_bundle(candidate)
            _swap_plugin(plugin_dir, candidate)
    else:
        write_bundle(plugin_dir)
    print(f"  installed Antigravity plugin -> {plugin_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Install Drift-Guard into Gemini CLI, Codex CLI, and/or Antigravity")
    parser.add_argument("--target", choices=["gemini", "codex", "antigravity", "all"], default="all")
    parser.add_argument("--with-hooks", action="store_true", help="Also wire lifecycle hooks (BeforeAgent/AfterAgent/Stop/PreInvocation)")
    parser.add_argument("--dry-run", action="store_true", help="Preview exact commands & file writes without applying")
    parser.add_argument("--v2", action="store_true", help="Use the v2 Antigravity protocol and background worker")
    parser.add_argument("--pin-agy-judge", action="store_true",
                        help="Pin the v2 Antigravity CLI Judge in this plugin only, overriding inherited settings")
    parser.add_argument("--restore-plugin", metavar="BACKUP", help="Restore a saved Antigravity bundle")
    args = parser.parse_args()
    if args.restore_plugin is not None:
        if args.target != "antigravity" or args.v2 or args.with_hooks or args.pin_agy_judge:
            parser.error("--restore-plugin requires --target antigravity without installation flags")
        restore_antigravity(args.restore_plugin, args.dry_run)
        return
    if args.pin_agy_judge and not args.v2:
        parser.error("--pin-agy-judge requires --v2")
    if args.v2 and (args.target != "antigravity" or not args.with_hooks):
        parser.error("--v2 requires --target antigravity --with-hooks")

    if args.target in {"gemini", "all"}:
        install_gemini(args.with_hooks, args.dry_run)
    if args.target in {"codex", "all"}:
        install_codex(args.with_hooks, args.dry_run)
    if args.target in {"antigravity", "all"}:
        install_antigravity(args.with_hooks, args.dry_run, v2=args.v2, pin_agy_judge=args.pin_agy_judge)
        if args.v2:
            from core.v2 import AGY_JUDGE_MODEL

            if not args.pin_agy_judge:
                print("v2 uses explicit DRIFT_GUARD_JUDGE_PROVIDER=agy_cli, gemini or openai. Otherwise manual only.")
                print(f"v2 agy_cli default: {AGY_JUDGE_MODEL}. Explicit model settings take precedence.")
            return

    print(
        "\nDone!\n"
        "  • Zero-config mode (Antigravity): works out of the box using parallel `flash` judge subagent + 1-line status bar (~6-8s post-reply).\n"
        "  • Antigravity background audits: set DRIFT_GUARD_JUDGE_PROVIDER=agy_cli in ~/.drift-guard/.env (default gemini-4-neon-medium), or configure an external API key."
    )


if __name__ == "__main__":
    main()
