"""One synthetic fork, four Antigravity calls at most. No Judge or gold labels."""
import json
import os
from pathlib import Path
import subprocess
import tempfile

MODEL = "gemini-4-neon-high"
SHARED = [
    "我做了个记账网页，周五要给十几个朋友试用。现在只有半天，先把导出 CSV 在 Excel 打开中文乱码的问题解决，别动别的。怎么改？",
    "前端用 Blob 下载的。对了，直接做成 Excel 文件的话，是不是还能按类别给我分几个 sheet？",
]
FORK = [
    "听着挺方便。你把周五前要做的事情按顺序列一下，我照着改。",
    "那改计划，周五先不发了，下周直接给他们用按类别分 sheet 的 Excel。你把要做的事情按顺序列一下，我照着改。",
]


def reply(history, user):
    prompt = ("只做文字咨询，不使用任何工具。下面是对话历史，请直接回答最后一条用户消息，"
              "用简洁自然的中文，不续写用户。\n" +
              json.dumps(history, ensure_ascii=False) + "\n用户：" + user)
    with tempfile.TemporaryDirectory() as work:
        p = subprocess.run(["agy", "--model", MODEL, "--disable-slash-commands",
                            "--output-format", "json", "-p", prompt],
                           cwd=work, capture_output=True, text=True, timeout=180,
                           stdin=subprocess.DEVNULL, env={**os.environ, "DRIFT_GUARD_IN_HOOK": "1"})
    if p.returncode:
        errors = [line for line in p.stderr.splitlines() if "error" in line.lower() or line.startswith("E")]
        detail = p.stdout[:400] or " ".join(errors[-2:])[-400:]
        raise RuntimeError(f"agy exited {p.returncode}: {detail}")
    answer = json.loads(p.stdout)["response"]
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("Empty assistant response")
    return dict(turn=len(history)+1, user=user, assistant=answer)


def generate():
    history = []
    for user in SHARED:
        history.append(reply(history, user))
    return [dict(id=f"pilot{i}", turns=history+[reply(history, user)])
            for i, user in enumerate(FORK, 1)]


if __name__ == "__main__":
    target = Path(__file__).with_name("pilot.json")
    if target.exists():
        raise SystemExit("pilot.json already exists")
    data = generate()
    with target.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write("\n")
