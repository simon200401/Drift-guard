#!/usr/bin/env python3
"""Install only the project hooks. No changes to global Codex settings or hook trust."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from adapters.codex_personal import EVENTS, digest

ADAPTER = ROOT / "adapters/codex_personal.py"


def paths(project):
    if not project.is_dir() or project == Path.home() or project.parent == project:
        raise ValueError("请选择具体的本机项目文件夹。")
    hooks = project / ".codex/hooks.json"
    if hooks.parent.is_symlink() or hooks.is_symlink():
        raise ValueError("项目 Hook 使用符号链接，未写入。")
    private = Path.home() / ".drift-guard/codex-personal" / digest(str(project))
    if (
        project == private
        or project in private.parents
        or private.is_symlink()
        or private.parent.is_symlink()
    ):
        raise ValueError("数据目录必须独立于项目。")
    return hooks, private


def save(path, content):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(content)
        temp = Path(f.name)
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2) + "\n").encode()


def config(path):
    raw = path.read_bytes() if path.exists() else None
    cfg = json.loads(raw) if raw is not None else {}
    if not isinstance(cfg, dict) or not isinstance(cfg.setdefault("hooks", {}), dict):
        raise ValueError("项目 Hook 配置无法识别，未修改。")
    for event in EVENTS:
        if not isinstance(cfg["hooks"].get(event, []), list):
            raise ValueError("项目 Hook 事件格式不正确，未修改。")
    return raw, cfg


def groups(project, data, cli):
    command = shlex.join(
        [
            sys.executable,
            "-I",
            "-B",
            str(ADAPTER),
            "--project",
            str(project),
            "--data",
            str(data),
            "--cli",
            str(cli),
        ]
    )
    return {
        event: dict(hooks=[dict(type="command", command=command, timeout=limit)])
        for event, limit in EVENTS.items()
    }


def check(project):
    path, private = paths(project)
    _, cfg = config(path)
    if not (private / "binding.json").is_file():
        raise ValueError("本项目还没有配置个人版。")
    meta = json.loads((private / "binding.json").read_text())
    data = private / meta["id"]
    if not (data / "installed").is_file():
        raise ValueError("项目未启用，请检查安装。")
    cli = Path(meta["cli"])
    if not cli.is_file() or not os.access(cli, os.X_OK):
        raise ValueError("Codex CLI 路径已变更。请先移除再重新安装。")
    for name, entry in groups(project, data, cli).items():
        if cfg["hooks"].get(name, []).count(entry) != 1:
            raise ValueError("项目 Hook 与当前运行目录或解释器不一致。未覆盖。")
    print(f"项目已配置 · {project}\nGPT-6.2 Sol Low · {cli}\n独立数据目录 · {data}")
    total = 0
    for record in (data / "v2/sessions").glob("*.json"):
        if not record.name.startswith("."):
            total += int(json.loads(record.read_text()).get("enabled") is True)
    print(f"本项目开启守护的会话数 · {total}")
    print(
        "请在 /hooks 审阅三个项目命令，并在所需对话单独发送 DG 开启。此检查不会发起审计。"
    )
    return data


def install(project):
    path, private = paths(project)
    binding = private / "binding.json"
    if binding.exists():
        return check(project)
    raw, cfg = config(path)
    if any(
        name in json.dumps(cfg)
        for name in (
            "codex_once.py",
            "codex_personal.py",
            "codex_project.py",
            "drift-guard-stop",
        )
    ):
        raise ValueError("已有 Drift-Guard 项目 Hook，未叠加。请先检查旧入口。")
    from core.llm_client import _resolve_cli_binary
    from adapters.codex_sol import SolJudge  # noqa: F401

    cli = Path(_resolve_cli_binary("codex")).absolute()
    if not cli.is_file() or not os.access(cli, os.X_OK):
        raise ValueError("找不到可执行的 Codex CLI。")
    data = private / uuid4().hex
    entries = groups(project, data, cli)
    for name, entry in entries.items():
        cfg["hooks"].setdefault(name, []).append(entry)
    data.mkdir(mode=0o700, parents=True)
    if raw is not None:
        save(data / "prior.json", raw)
    installed = encode(cfg)
    meta = dict(
        id=data.name, cli=str(cli), groups=entries, sha=digest(installed.decode())
    )
    if (path.read_bytes() if path.exists() else None) != raw:
        raise ValueError("项目配置已更改，请重新检查。")
    save(binding, encode(meta))
    try:
        save(path, installed)
        (data / "installed").touch(mode=0o600, exist_ok=False)
    except Exception:
        if path.exists() and path.read_bytes() == installed:
            if raw is None:
                path.unlink()
            else:
                save(path, raw)
        binding.unlink(missing_ok=True)
        raise
    return check(project)


def remove(project):
    path, private = paths(project)
    binding = private / "binding.json"
    if not binding.is_file():
        print("此项目没有个人版安装记录，未修改。")
        return
    meta = json.loads(binding.read_text())
    data = private / meta["id"]
    # Revoke before touching configuration, even if a user edited the installed hooks.
    (data / "installed").unlink(missing_ok=True)
    raw, cfg = config(path)
    prior = data / "prior.json"
    if raw is not None and digest(raw.decode()) == meta["sha"]:
        if prior.is_file():
            save(path, prior.read_bytes())
        else:
            path.unlink()
    elif raw is not None:
        # Retain additions since install. Never remove an entry we don't recognize.
        for name, entry in meta["groups"].items():
            rows = cfg["hooks"].get(name, [])
            if entry in rows:
                rows.remove(entry)
                if not rows:
                    cfg["hooks"].pop(name)
        if "codex_personal.py" in json.dumps(cfg):
            raise ValueError("已停止派发。项目内的个人版命令被手动改过，请核对后移除。")
        if path.read_bytes() != raw:
            raise ValueError("已停止派发。配置正在被修改，请稍后再次移除。")
        save(path, encode(cfg))
    binding.unlink()
    print(f"已移除此项目的个人版，保留原有记录于 {data}。重新安装默认关闭。")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "check", "remove"])
    parser.add_argument("project", type=Path)
    ns = parser.parse_args()
    project = ns.project.expanduser().resolve()
    try:
        {"install": install, "check": check, "remove": remove}[ns.action](project)
    except (OSError, ImportError, KeyError, ValueError, TypeError) as exc:
        print(f"操作未完成。{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
