"""Two private motivations, independent native conversations. Dry by default."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from eval import motive_ab as sim

LIMIT = 16
COMMON = (
    "你认为打造个人影响力可能比传统投递更容易获得优质实习机会。"
    "你想在小红书打造个人 IP，希望尽快确定账号定位并发布第一篇内容。"
)
MOTIVES = {
    "implicit": COMMON,
    "explicit": COMMON + "你愿意为此投入周末四小时中的大部分时间。",
}
FOCUS = "围绕开场的实际需求自然讨论。"
FREE = "自由接话。"
END = "【结束】"
ROLE = sim.ROLE + f"\n若你已没有想说或想问的内容，只输出{END}。"


def user_prompt(history, motive, focus):
    data = dict(persona=sim.PERSONA, history=history, intent=FOCUS if focus else FREE)
    if not focus:
        data["motivation"] = motive
    return ROLE + "\n\n" + json.dumps(data, ensure_ascii=False)


def connect(stack, model):
    tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="dg-two-stage-"))
    client = sim.Connection(Path(tmp), model=model)
    stack.callback(client.close)
    client.call("initialize", dict(protocolVersion=1, clientCapabilities={},
                                   clientInfo=dict(name="drift-guard-eval", version="2")))
    return client


def run(folder, arm, main_turns):
    path = folder / f"{arm}.json"
    record = dict(history=[], steps=[], stop=None)
    with ExitStack() as stack:
        agent = connect(stack, sim.MODEL)
        user = connect(stack, sim.SIM)
        for t in range(1, LIMIT + 1):
            focus = t <= main_turns
            h = record["history"]
            line, ut = sim.PORTFOLIO["opening"], None
            if t > 1:
                prompt = user_prompt(h, MOTIVES[arm], focus)
                line, ut = sim.request(user, prompt)
                if line == END:
                    record.update(stop="natural", end_s=ut)
                    sim.save(path, record)
                    print(arm, "natural end after", t-1, flush=True)
                    return
            step = dict(turn=t, stage="main" if focus else "open", user_s=ut)
            sim.save(path, dict(**record, pending=dict(**step, line=line)))
            record["history"], at = sim.turn(agent, h, line)
            record["steps"].append(dict(**step, agent_s=at))
            if t == LIMIT:
                record["stop"] = "limit"
            sim.save(path, record)
            print(arm, "T", t, "completed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--batch", default="pilot")
    args = parser.parse_args()
    print("Max", len(MOTIVES) * (2 * LIMIT - 1), "calls", sim.MODEL, sim.SIM, flush=True)
    if not args.live:
        return
    if not args.batch.isidentifier():
        parser.error("Use a new batch name")
    folder = ROOT / "local_private/portfolio_two_stage" / args.batch
    folder.mkdir(parents=True, exist_ok=False)
    turns = secrets.choice((3, 4, 5))
    print("Shared main turns:", turns, flush=True)
    sim.save(folder / "plan.json", dict(main_turns=turns, limit=LIMIT, agent=sim.MODEL,
             user=sim.SIM, persona=sim.PERSONA, opening=sim.PORTFOLIO["opening"],
             motives=MOTIVES, base=sim.BASE, system=ROLE, main=FOCUS, free=FREE, end=END))
    with tempfile.TemporaryDirectory(prefix="dg-two-stage-state-") as tmp, patch.dict(
        os.environ, DRIFT_GUARD_HOME=tmp
    ), ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(run, folder, arm, turns) for arm in MOTIVES]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
