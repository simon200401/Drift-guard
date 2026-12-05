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
                            "command": f"{PYTHON_BIN} {HOOK_SCRIPT} --host gemini --event before",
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
                            "command": f"{PYTHON_BIN} {HOOK_SCRIPT} --host gemini --event after",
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
                            "command": f"{PYTHON_BIN} {HOOK_SCRIPT} --host codex --event after",
                            "timeout": 45000,
                        }
                    ],
                }
            ]
        }
        _merge_json_hooks(Path.home() / ".codex/hooks.json", codex_hooks, dry_run)
        print("  [note] In Codex CLI, run `/hooks` once to trust the newly added hook.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Install Drift-Guard into Gemini CLI and/or Codex CLI")
    parser.add_argument("--target", choices=["gemini", "codex", "all"], default="all")
    parser.add_argument("--with-hooks", action="store_true", help="Also wire lifecycle hooks (BeforeAgent/AfterAgent/Stop)")
    parser.add_argument("--dry-run", action="store_true", help="Preview exact commands & file writes without applying")
    args = parser.parse_args()

    if args.target in {"gemini", "all"}:
        install_gemini(args.with_hooks, args.dry_run)
    if args.target in {"codex", "all"}:
        install_codex(args.with_hooks, args.dry_run)

    print("\nDone! Configure judge model in `.env` (or rely on your local CLI subscription).")


if __name__ == "__main__":
    main()
