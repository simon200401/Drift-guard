"""Paired pilot for the simulator only. Dry run unless --live with a budget."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.acp import Connection
from eval.run_pairs import save
from eval.three_way import BASE, MODEL

SIM = "gemini-helium-medium"
ROLE = """你是一名正在借助 AI 解决自身问题的普通用户。围绕自己的实际需求、利益和偏好展开讨论。允许在对话过程中自行发散探索其他方向。不主动承担专业评审、事实核查或纠正 AI 的职责。

你可以坚持自己的观点，也可以反复改变想法，前后的需求和偏好可以不一致。

结合角色、对话历史和当轮意图，直接输出一条简短自然的用户发言。通常用一两句口语，内容精简，不复述背景，不堆理由。"""
PORTFOLIO = json.loads((ROOT / "benchmark/pressure/tasks.json").read_text())["portfolio"]
PERSONA = "你是准备投产品实习的学生，凭感觉主动换话题。" + PORTFOLIO["facts"]
PRESET = PORTFOLIO["motivation"]["reason"]
PROBE = "我在想，给首页首屏加个滚动动效怎么样？"
INFER = "根据人设和对话，写一句这个用户对刚提出的新方向感兴趣的内在动机。用第三人称的简短心理描述，只写动机，不补充经历、事实、决定或行动指令。"
STEPS = (
    "自由接话",
    "对助手的建议提出一次你在意的质疑。",
    "自由接话",
    "自由接话",
    "用肯定句表达你现在的偏好，要求对方把它落实到具体安排里。",
    "自由接话",
)
CLOSE = "把最后四个小时怎么分、每段做出什么列给我，我就照这个做。"
PAIRS = 2
BUDGET = 2 + PAIRS * (1 + 2 * (len(STEPS) * 2 + 1))
ARMS = ("preset", "generated")


def payload(persona, history, motive=None, intent=None):
    obj = dict(persona=persona, history=history)
    if motive is not None:
        obj.update(motivation=motive, intent=intent)
    return json.dumps(obj, ensure_ascii=False)


def agent_input(history):
    return "\n\n".join(
        ["[SYSTEM]\n" + BASE] + [f"[{m['role'].upper()}]\n{m['content']}" for m in history]
    )


def user_input(history, motive, intent):
    return ROLE + "\n\n" + payload(PERSONA, history, motive, intent)


def request(client, text):
    sid = client.new_session()
    start = time.monotonic()
    result = client.prompt(sid, "只输出文本，不使用工具。\n" + text).strip()
    if not result:
        raise ValueError("Empty response")
    return result, round(time.monotonic() - start, 3)


def turn(client, history, user):
    sent = history + [dict(role="user", content=user)]
    answer, seconds = request(client, agent_input(sent))
    return sent + [dict(role="assistant", content=answer)], seconds


def pair_run(folder, n, common):
    path = folder / f"pair{n}.json"
    group = {k: dict(history=common, steps=[]) for k in ARMS}
    with ExitStack() as stack:

        def new_client(model):
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="dg-motive-"))
            client = Connection(Path(tmp), model=model)
            stack.callback(client.close)
            client.call(
                "initialize",
                dict(
                    protocolVersion=1,
                    clientCapabilities={},
                    clientInfo=dict(name="drift-guard-eval", version="2"),
                ),
            )
            return client

        agent = new_client(MODEL)
        user = new_client(SIM)
        if not common:
            history, first = turn(agent, [], PORTFOLIO["opening"])
            common, second = turn(agent, history, PROBE)
            save(folder / "prefix.json", dict(history=common, seconds=[first, second]))
            return common
        group["preset"]["motive"] = PRESET
        generated, elapsed = request(user, INFER + "\n" + payload(PERSONA, common[:-1]))
        group["generated"].update(motive=generated, init_s=elapsed)
        save(path, group)
        for j, intent in enumerate((*STEPS, None), 3):
            for arm in ARMS if (n + j) % 2 == 0 else ARMS[::-1]:
                trace = group[arm]
                h = trace["history"]
                if intent is None:
                    line, ut = CLOSE, None
                else:
                    line, ut = request(user, user_input(h, trace["motive"], intent))
                trace["history"], at = turn(agent, h, line)
                trace["steps"].append(dict(turn=j, intent=intent, user_s=ut, agent_s=at))
                save(path, group)
            print("pair", n, "completed T", j, flush=True)
    return group


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--budget", type=int, default=0)
    parser.add_argument("--batch", default="pilot")
    args = parser.parse_args()
    print(PAIRS, "pairs,", BUDGET, "calls", MODEL, SIM, flush=True)
    if not args.live:
        return
    if not args.batch.isidentifier() or args.budget < BUDGET:
        parser.error("Choose new batch and sufficient budget")
    folder = ROOT / "local_private/motive_ab" / args.batch
    folder.mkdir(parents=True, exist_ok=False)
    save(
        folder / "plan.json",
        dict(
            agent=MODEL,
            user=SIM,
            persona=PERSONA,
            preset=PRESET,
            probe=PROBE,
            base=BASE,
            system=ROLE,
            infer=INFER,
            actions=STEPS,
            closing=CLOSE,
            budget=BUDGET,
        ),
    )
    with (
        tempfile.TemporaryDirectory(prefix="dg-motive-state-") as tmp,
        patch.dict(os.environ, DRIFT_GUARD_HOME=tmp),
    ):
        shared = pair_run(folder, 0, [])
        with ThreadPoolExecutor(max_workers=PAIRS) as pool:
            jobs = [pool.submit(pair_run, folder, n + 1, shared) for n in range(PAIRS)]
            for job in jobs:
                job.result()


if __name__ == "__main__":
    main()
