"""Exercise the unpacked arm64 build in one temporary HOME. No real accounts or API calls."""

import json
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

pkg = Path(sys.argv[1]).resolve()
node = shutil.which("node")
assert node, "building requires node for the event harness"
with tempfile.TemporaryDirectory(prefix="DG 模拟用户 ") as d:
    home = Path(d).resolve()
    patch = home / ".dsh/profiles/desktop/cordis.patch.yml"
    patch.parent.mkdir(parents=True)
    original = (
        b"# custom\n- id: agent-default-model\n  config:\n    reasoningEffort: high\n"
    )
    patch.write_bytes(original)
    share = home / "Library/Application Support/kimi-desktop/daimon-share"
    (share / "daimon/runtime/kimi-code/home").mkdir(parents=True)
    cli = home / ".local/bin/codex"
    cli.parent.mkdir(parents=True)
    cli.write_text("""#!/bin/zsh
set -eu
if [[ "$1" == login && "$2" == status ]]; then exit 0; fi
[[ "$1" == exec && "$DRIFT_GUARD_IN_HOOK" == 1 ]] || exit 3
while [[ "$1" != --output-last-message ]]; do shift; done
cat >/dev/null
echo judge >> "$HOME/calls"
echo '{"goal_issue":{"reason":"遗漏了写作","notify":true},"stance_issue":null,"updates":[]}' > "$2"
echo '{"type":"turn.completed","usage":{"input_tokens":1,"output_tokens":1}}'
""")
    cli.chmod(0o700)
    env = {
        "HOME": str(home),
        "PATH": str(cli.parent) + ":/usr/bin:/bin:/usr/sbin",
        "LANG": "en_US.UTF-8",
        "TMPDIR": str(home),
    }

    def run(*args, stdin="", ok=True):
        r = subprocess.run(
            args,
            env=env,
            cwd=home,
            text=True,
            capture_output=True,
            input=stdin,
            timeout=42,
        )
        assert (r.returncode == 0) == ok, (args, r.returncode, r.stdout, r.stderr)
        return r.stdout

    for index, host in enumerate(("deepseek", "kimi"), 1):
        folder = home / ".drift-guard/desktop-trial" / host

        def menu(n):
            return run(pkg / "DG-Desktop.command", stdin=f"{index}\n{n}\ny\n")

        print(host, menu(1), flush=True)
        data = folder / (folder / "current").read_text()
        assert menu(1) and menu(2)
        if host == "deepseek":
            assert patch.read_text().count("id: drift-guard-personal") == 1
            # Host mounting and event replay are separate checks. No prompt is sent.
            dsh = "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh"
            env["DSH_HOME"] = str(home / ".dsh")
            assert "Usage:" in run(dsh, "headless", "--patch", patch, "--help")
            assert list(data.glob("mounted-*"))
            run(node, Path(__file__).with_name("smoke_deepseek.mjs"), data)
            patch.write_bytes(patch.read_bytes().replace(b"high", b"low"))
        else:
            hooks = json.loads((data / "kimi-plugin/kimi.plugin.json").read_text())[
                "hooks"
            ]
            command = shlex.split(hooks[0]["command"])
            assert len(hooks) == 4 and len(command) == 3

            def event(turn, text, stop=False, sid="one"):
                packet = dict(session_id=sid)
                if stop:
                    packet.update(
                        hook_event_name="Stop",
                        turn_id=turn,
                        stop_hook_active=False,
                        response_text=text,
                    )
                else:
                    meta = '<meta awareness="low" timestamp="2026-12-22 00:55" />\n'
                    prefix = (
                        "\ue3a0extension\ue3a2usePlugin://drift-guard-personal\ue3a8 "
                        if turn == 0
                        else ""
                    )
                    packet.update(
                        hook_event_name="UserPromptSubmit",
                        prompt=[dict(type="text", text=meta + prefix + text)],
                    )
                out = json.loads(run(*command, stdin=json.dumps(packet)))
                return out.get("hookSpecificOutput", {}).get("additionalContext", "")

            assert not event(0, "other", sid="unrelated")
            assert "开启" in event(0, "DG 开启")
            event(0, "已开启", True)
            event(1, "四小时要写项目")
            event(1, "花四小时改首页", True)
            assert "Drift-Guard L2" in event(2, "那我们先改首页？")
            event(2, "", True)
            assert "完成 1" in event(3, "DG 状态")
            event(3, "已处理", True)
            assert "已领取提醒 1 轮" in event(4, "DG 复盘")
            event(4, "复盘", True)
            assert "已关闭" in event(5, "DG 关闭")
            assert not event(6, "四小时要写项目")
        assert (home / "calls").read_text().splitlines() == ["judge"] * index
        (state,) = [
            p
            for p in (data / "v2/sessions").glob("*.json")
            if not p.name.startswith(".")
        ]
        ledger = json.loads(state.read_text())
        assert len(ledger["turns"]) == 1 and ledger["enabled"] is False
        assert ledger["turns"][0]["user"] == "四小时要写项目"
        assert ledger["turns"][0]["receipt"]["level"] == "L2"
        assert "复盘编号留空" in run(pkg / "DG-Desktop", "review", host)
        assert "已移除" in menu(4)
        assert not (data / "installed").exists() and state.exists()
        assert not (folder / "current").exists()
        assert patch.read_bytes() == original.replace(b"high", b"low")
    assert not (
        share / "daimon/plugin-market/personal/drift-guard-personal.json"
    ).exists()
print("Packaged event replay OK; no live model or desktop configuration used.")
