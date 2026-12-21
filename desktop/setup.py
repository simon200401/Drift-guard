"""Local installer. Each installation is namespaced, revocable, and off by default."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid
from contextlib import contextmanager
import fcntl

from codex_personal import save, encode
from desktop.runtime import HOSTS, PLUGIN

VERSION = "0.1.0"
BINARY = "DG-Desktop"
MARK = "# Drift-Guard personal "
END = "# End Drift-Guard personal "
KIMI = Path("/Applications/Kimi.app/Contents/Resources/resources/daimon-bundle")
DSH = Path("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh")


def require(value, msg):
    if not value:
        raise ValueError(msg)


def load(path):
    return json.loads(path.read_text())


def owned(path):
    for p in [path, *path.parents]:
        if p == Path.home():
            break
        require(not p.is_symlink(), f"遇到符号链接，未继续写入。请核对 {p}")
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def root(host):
    return owned(Path.home() / ".drift-guard" / "desktop-trial" / host)


def patch_path():
    return owned(Path.home() / ".dsh/profiles/desktop/cordis.patch.yml")


def share():
    return owned(Path.home() / "Library/Application Support/kimi-desktop/daimon-share")


def market():
    return owned(share() / "daimon/plugin-market/personal" / (PLUGIN + ".json"))


def kimi_installed():
    p = owned(share() / "daimon/runtime/kimi-code/home/plugins/installed.json")
    return (
        next((v for v in load(p)["plugins"] if v.get("id") == PLUGIN), None)
        if p.exists()
        else None
    )


@contextmanager
def admin_lock(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with owned(folder / ".lock").open("ab") as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        yield


def segment(data):
    path = json.dumps(str(data / "deepseek.mjs"), ensure_ascii=False)
    return (
        f"\n{MARK}{data.name}\n- insert:\n    - id: {PLUGIN}\n"
        f"      name: {path}\n{END}{data.name}\n"
    )


def strip_segment(text, data):
    """Accept the verified YAML line wrapping and preserve every unrelated byte."""
    start = MARK + data.name + "\n"
    end = END + data.name
    require(
        text.count(start) == text.count(end) == 1,
        "配置标记已变化，已停止自动改写，请核对 DeepSeek 配置。",
    )
    left, _, tail = text.partition(start)
    middle, _, right = tail.partition(end)
    plain = re.sub(r"\\\n[ \t]+", "", middle)
    expected = segment(data).split(start, 1)[1].split(end, 1)[0]
    if plain != expected:
        # Some profile writers turn a quoted path into a single-quoted or plain scalar.
        path = str(data / "deepseek.mjs")
        require(
            plain
            in [
                expected.replace(json.dumps(path, ensure_ascii=False), alt)
                for alt in [path, "'" + path.replace("'", "''") + "'"]
            ],
            "接入段被改写，已停止自动删除，请核对 DeepSeek 配置。",
        )
    if left.endswith("\n\n"):
        left = left[:-1]
    return left + right.removeprefix("\n")


def write_patch(path, previous, after):
    require(path.read_bytes() == previous, "配置在安装过程中改变，请重试。")
    save(path, after)


def dsh_prepare(data, package):
    p = patch_path()
    require(
        p.is_file() and DSH.is_file(),
        "请安装 DeepSeek Harness，并先启动一次默认桌面配置。",
    )
    raw = p.read_bytes()
    text = raw.decode()
    require(PLUGIN not in text and MARK not in text, "已有同名接入，请先检查原安装。")
    require("\r" not in text, "配置使用非默认换行方式，未修改。")
    lines = [
        s for s in text.splitlines() if s.strip() and not s.lstrip().startswith("#")
    ]
    require(
        not lines
        or (
            lines[0].startswith("- ")
            and not any(s.strip() in ("...", "---") for s in lines)
        ),
        "只支持默认列表格式的桌面配置，未修改原文件。",
    )
    shutil.copy2(package / "deepseek.mjs", data / "deepseek.mjs")
    addition = segment(data)
    # Validate the exact entry with the vendor CLI, using an empty, temporary home.
    with tempfile.TemporaryDirectory() as scratch:
        overlay = Path(scratch) / "trial.yml"
        overlay.write_text(addition)
        result = subprocess.run(
            [str(DSH), "web", "--patch", str(overlay), "--dump-config"],
            cwd=scratch,
            env={"PATH": "/usr/bin:/bin", "DSH_HOME": scratch, "HOME": scratch},
            capture_output=True,
            timeout=25,
        )
        require(
            result.returncode == 0 and PLUGIN.encode() in result.stdout,
            "此版 DeepSeek 未能识别插件配置，未写入桌面端。",
        )
    save(data / "original.yml", raw)
    write_patch(p, raw, raw + addition.encode())


def kimi_prepare(data):
    require(
        (share() / "daimon/runtime/kimi-code/home").is_dir(),
        "请先打开 Kimi Work 完成初始化。",
    )
    require(
        not market().exists() and not kimi_installed(),
        "已有同名插件，请先核对并移除原插件。",
    )
    native = KIMI / "bin/kimi-daimon"
    node = Path("/Applications/Kimi.app/Contents/Resources/resources/runtime/node")
    require(
        native.is_file() and node.is_file(), "找不到 Kimi Work 的本地插件安装工具。"
    )
    folder = data / "kimi-plugin"
    command = shlex.join([str(data / "runtime" / BINARY), "event", "kimi"])
    value = dict(
        name=PLUGIN,
        version=VERSION,
        description="只在单独发送 DG 开启 的会话复核。问答与记忆交给 Codex CLI，消耗额度并在本机留存。",
        interface=dict(
            displayName="Drift-Guard 个人试用",
            defaultLocale="zh-CN",
            category="PRODUCTIVITY",
            hostKind="local",
            tryPrompts=["DG 开启"],
        ),
        hooks=[
            dict(event=k, command=command, timeout=t)
            for k, t in [
                ("UserPromptSubmit", 15),
                ("Stop", 5),
                ("Interrupt", 3),
                ("StopFailure", 3),
            ]
        ],
    )
    save(folder / "kimi.plugin.json", encode(value))
    p = subprocess.run(
        [
            str(native),
            "--node",
            str(node),
            "kimi-plugin",
            "register-personal",
            str(folder),
            "--share-dir",
            str(share()),
            "--json",
        ],
        capture_output=True,
        timeout=30,
    )
    require(
        p.returncode == 0
        and market().exists()
        and load(market()).get("sourcePath") == str(folder),
        "Kimi Work 未确认登记。请核对版本与个人插件市场。",
    )


def cli_ready(path):
    if not path.is_file() or not os.access(path, os.X_OK):
        return False
    return (
        subprocess.run(
            [str(path), "login", "status"], capture_output=True, timeout=15
        ).returncode
        == 0
    )


def current(host):
    path = owned(root(host) / "current")
    require(path.exists(), "还没有配置此客户端。")
    tag = path.read_text()
    require(re.fullmatch("[0-9a-f]{32}", tag), "安装编号损坏。")
    return owned(root(host) / tag)


def install(host, package):
    base = root(host)
    if (base / "current").exists():
        return check(host)
    cli = shutil.which("codex")
    require(cli and cli_ready(Path(cli)), "请先安装并登录 Codex CLI，再运行安装。")
    data = base / uuid.uuid4().hex
    data.mkdir(mode=0o700)
    try:
        runtime = data / "runtime"
        runtime.mkdir()
        shutil.copy2(package / BINARY, runtime / BINARY)
        shutil.copytree(package / "_internal", runtime / "_internal", symlinks=True)
        if host == "deepseek":
            dsh_prepare(data, package)
        else:
            kimi_prepare(data)
        info = {
            "host": host,
            "version": VERSION,
            "cli": cli,
            "binary": digest(runtime / BINARY),
        }
        save(base / "current", data.name.encode())
        save(data / "installed", encode(info))
    except Exception:
        (data / "installed").unlink(missing_ok=True)
        # Do not erase a foreign file, even on failed installation.
        if host == "deepseek" and (data / "original.yml").exists():
            orig = (data / "original.yml").read_bytes()
            if patch_path().read_bytes() == orig + segment(data).encode():
                write_patch(patch_path(), orig + segment(data).encode(), orig)
        if (
            host == "kimi"
            and market().exists()
            and load(market()).get("sourcePath") == str(data / "kimi-plugin")
        ):
            market().unlink()
        if (base / "current").exists() and current(host) == data:
            (base / "current").unlink()
        shutil.rmtree(data, ignore_errors=True)
        raise
    print("配置已写入。所有会话默认关闭。")
    check(host)


def check(host):
    data = current(host)
    path = data / "installed"
    require(path.exists(), "已停用。请完成移除后再安装。")
    info = load(path)
    require(
        info["host"] == host and digest(data / "runtime" / BINARY) == info["binary"],
        "运行文件已变化，请先移除。",
    )
    if host == "deepseek":
        strip_segment(patch_path().read_text(), data)
        mounted = False
        for f in data.glob("mounted-*"):
            try:
                os.kill(int(f.name.split("-")[1]), 0)
                mounted = True
            except (OSError, ValueError):
                pass
        print(
            "DeepSeek 已加载插件。"
            if mounted
            else "已写入配置，暂未确认加载。请正常退出并重开 DeepSeek Harness。"
        )
    else:
        require(
            market().exists()
            and load(market()).get("sourcePath") == str(data / "kimi-plugin"),
            "个人市场中未找到此次登记。",
        )
        item = kimi_installed()
        if item and item.get("enabled"):
            path = Path(item["root"]) / "kimi.plugin.json"
            require(
                load(path).get("hooks")
                == load(data / "kimi-plugin/kimi.plugin.json")["hooks"],
                "Kimi 已装版本不匹配。",
            )
            print("Kimi Work 插件已安装并启用，首次请在新任务中选择本插件。")
        else:
            print(
                "仅完成登记。请到 Kimi Work → 插件 → 个人，安装并启用 Drift-Guard 个人试用。"
            )
    print("本机审计目录", data)
    print("已开启会话", len(list((data / "enabled").glob("*"))))
    print("审计模型 GPT-6.2 Sol Low ·", info["cli"])
    print(
        "登录检查通过。"
        if cli_ready(Path(info["cli"]))
        else "登录不可用，请检查 Codex CLI。"
    )
    print("新对话单独发送 DG 开启。聊一轮后用 DG 状态 核对完成数。")


def remove(host):
    data = current(host)
    # Disable new claims and worker calls first, including when cleanup needs assistance.
    (data / "installed").unlink(missing_ok=True)
    if host == "deepseek":
        p = patch_path()
        raw = p.read_bytes()
        text = raw.decode()
        old = (data / "original.yml").read_bytes()
        if raw == old + segment(data).encode():
            write_patch(p, raw, old)
        elif PLUGIN in text or MARK in text:
            write_patch(p, raw, strip_segment(text, data).encode())
    else:
        if kimi_installed():
            print(
                "已停止审计。请到 Kimi Work → 插件 → 已安装，卸载 Drift-Guard 个人试用，再选 4 完成移除。"
            )
            return
        if market().exists():
            require(
                load(market()).get("sourcePath") == str(data / "kimi-plugin"),
                "市场条目已变更，未删除。",
            )
            market().unlink()
    (root(host) / "current").unlink()
    for sub in ("runtime", "enabled", "kimi-plugin"):
        if (data / sub).exists():
            shutil.rmtree(owned(data / sub))
    for name in ("deepseek.mjs", "original.yml"):
        (data / name).unlink(missing_ok=True)
    print("接入已移除，请正常重开客户端。此前已发送的请求无法撤回。")
    print("保留本地记录（删除此目录可清除本次记录）", data)


def review(host, identifier):
    from core.v2.store import Store
    from adapters.personal_review import code, summary, snapshot

    data = current(host)
    store = Store(data)
    items = store.sessions()
    if not items:
        print("当前安装还没有可复盘的会话。")
        return
    if not identifier:
        for row in items:
            print(code(row["session_id"]), row["turns"], "条记录")
        print("复盘编号留空可返回。")
        return
    matches = [
        row["session_id"] for row in items if code(row["session_id"]) == identifier
    ]
    require(len(matches) == 1, "没有对应的唯一编号。")
    state = store.read(matches[0])
    print(summary(state))
    print(snapshot(state, data))


def main():
    os.umask(0o077)
    if sys.argv[1:2] == ["worker"]:
        del sys.argv[1]
        from adapters.codex_sol import run_worker

        return run_worker()
    if sys.argv[1:2] == ["event"]:
        from desktop.runtime import hook

        return hook(sys.argv[2])
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["install", "check", "remove", "review"])
    parser.add_argument("host", choices=HOSTS)
    parser.add_argument("identifier", nargs="?")
    args = parser.parse_args()
    try:
        with admin_lock(root(args.host)):
            if args.action == "install":
                install(args.host, Path(sys.executable).resolve().parent)
            if args.action == "check":
                check(args.host)
            if args.action == "remove":
                remove(args.host)
            if args.action == "review":
                review(args.host, args.identifier)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        print("未完成。", e, file=sys.stderr)
        return 1
