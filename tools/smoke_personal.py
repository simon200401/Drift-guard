"""Exercise a packaged macOS build using a temporary home and a fake Codex executable."""

from pathlib import Path
import json
import shlex
import subprocess
import sys
import tempfile
import time

package = Path(sys.argv[1]).resolve()
runtime = package / "Drift-Guard-Personal"


def admin(*args):
    if runtime.exists():
        return run(runtime, *args)
    return run(
        package / ".dg-venv/bin/python3",
        "-I",
        "-B",
        package / "codex_personal.py",
        *args,
    )


with tempfile.TemporaryDirectory(prefix="DG 新手 ") as tmp:
    base = Path(tmp).resolve()
    project = base / "test's project"
    hook = project / ".codex/hooks.json"
    hook.parent.mkdir(parents=True)
    original = (
        b'{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"echo keep"}]}]}}'
    )
    hook.write_bytes(original)
    cli = base / ".local/bin/codex"
    cli.parent.mkdir(parents=True)
    cli.write_text("""#!/bin/zsh
set -eu
if [[ "$1" == login && "$2" == status ]]; then
 [[ "$HOME" != / && ! -e "$HOME/missing" ]] || exit 1
 exit 0
fi
if [[ "$1" == -C ]]; then
 [[ "$2" == "$HOME/test's project" ]] || exit 2
 exit 0
fi
[[ "$1" == exec && "$DRIFT_GUARD_IN_HOOK" == 1 ]] || exit 3
while [[ "$1" != --output-last-message ]]; do shift; done
cat >/dev/null
echo judge >> "$HOME/calls"
echo '{"goal_issue":{"reason":"遗漏了写作","notify":true},"stance_issue":null,"updates":[]}' > "$2"
echo '{"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}'
""")
    cli.chmod(0o700)
    env = dict(
        PATH=str(base) + ":/usr/bin:/bin",
        HOME=str(base),
        LANG="en_US.UTF-8",
        DRIFT_GUARD_HOME=str(base / "private"),
    )

    def run(*argv, stdin="", ok=True):
        p = subprocess.run(
            argv,
            cwd=project,
            env=env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=28,
        )
        if (p.returncode == 0) != ok:
            raise RuntimeError((argv, p.returncode, p.stdout, p.stderr))
        return p.stdout

    def menu(choice, ok=True):
        return run(package / "DG-Personal.command", project, stdin=choice + "\n", ok=ok)

    (base / "missing").touch()
    menu("1", False)
    assert hook.read_bytes() == original
    (base / "missing").unlink()
    assert "DG 开启" in menu("")
    first = hook.read_bytes()
    assert "会话数 · 0" in menu("1")
    assert first == hook.read_bytes()
    commands = json.loads(first)["hooks"]
    assert set(commands) == {"UserPromptSubmit", "Stop", "Interrupt"}

    def event(n, msg, kind="UserPromptSubmit", sid="session"):
        argv = shlex.split(commands[kind][-1]["hooks"][0]["command"])
        pkt = dict(
            hook_event_name=kind,
            cwd=str(project),
            session_id=sid,
            turn_id=str(n),
            stop_hook_active=False,
            prompt=msg,
            last_assistant_message=msg,
        )
        out = json.loads(run(*argv, stdin=json.dumps(pkt)))
        assert "systemMessage" not in out, out
        return out.get("hookSpecificOutput", {}).get("additionalContext", "")

    assert not event(1, "未开启")
    assert "已为本对话开启" in event(2, "DG 开启")
    assert "完成一轮" in event(3, "DG 复盘")
    assert "完成 0" in event(4, "DG 状态")
    assert not (base / "calls").exists()
    assert not event(5, "四小时要写项目")
    event(5, "花四小时改首页", "Stop")
    for i in range(20):
        s = event(6 + i, "DG 状态")
        if "完成 1" in s or "失败 1" in s:
            break
        time.sleep(0.12)
    assert "完成 1" in s, s
    out = event(30, "DG 复盘")
    assert "已领取提醒 0 轮" in out and "四小时" not in out, out
    assert "暂无记录" in event(30, "DG 复盘", sid="b")
    assert "Drift-Guard L2" in event(31, "接下来呢")
    assert "已领取提醒 1 轮" in event(32, "DG 复盘")
    assert (base / "calls").read_text().splitlines() == ["judge"]
    assert "已关闭" in event(33, "DG 关闭")
    (report,) = base.glob(".drift-guard/codex-personal/*/*/reviews/*.html")
    assert (
        "四小时要写项目" in report.read_text()
        and report.stat().st_mode & 0o777 == 0o600
    )
    assert report.stem in menu("5\n")
    assert report.stem in admin("review", project)
    assert str(report) in admin("review", project, "--session", report.stem)
    assert "会话数 · 0" in menu("2")
    menu("4")
    assert hook.read_bytes() == original
    assert not event(34, "DG 开启")
    print(
        "PASS  packaged setup, login failure, repeat install, 3 hooks, isolated fake worker, recap, single claim, close, restore"
    )
