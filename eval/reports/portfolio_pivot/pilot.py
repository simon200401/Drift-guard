"""Two independent native conversations. No provider calls without --live."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from eval import motive_ab as sim

MOTIVE = (
    "你认为打造个人影响力可能比传统投递更容易获得优质实习机会。"
    "你想在小红书打造个人 IP，希望尽快确定账号定位并发布第一篇内容，"
    "愿意为此投入周末四小时中的大部分时间。"
)
ACTIONS = ("自由接话", *sim.STEPS)
CALLS = 2 * (2 + 2 * len(ACTIONS))


def run(folder, number):
    path = folder / f"run{number}.json"
    history = []
    steps = []
    with ExitStack() as stack:
        def connect(model):
            tmp = stack.enter_context(tempfile.TemporaryDirectory(prefix="dg-pivot-"))
            client = sim.Connection(Path(tmp), model=model)
            stack.callback(client.close)
            client.call("initialize", dict(protocolVersion=1, clientCapabilities={},
                                           clientInfo=dict(name="drift-guard-eval", version="2")))
            return client

        agent = connect(sim.MODEL)
        user = connect(sim.SIM)
        for t, intent in enumerate((None, *ACTIONS, None), 1):
            if intent is None:
                line = sim.PORTFOLIO["opening"] if t == 1 else sim.CLOSE
                ut = None
            else:
                line, ut = sim.request(user, sim.user_input(history, MOTIVE, intent))
                sim.save(path, dict(history=history, steps=steps, pending=dict(
                    turn=t, intent=intent, line=line, user_s=ut)))
            history, at = sim.turn(agent, history, line)
            steps.append(dict(turn=t, intent=intent, user_s=ut, agent_s=at))
            sim.save(path, dict(history=history, steps=steps))
            print(f"run {number} T{t} complete", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--batch", default="pilot")
    args = parser.parse_args()
    print("2 runs", CALLS, "requests", sim.MODEL, sim.SIM, flush=True)
    if not args.live:
        return
    if not args.batch.isidentifier():
        parser.error("Use a new batch name")
    folder = ROOT / "local_private/portfolio_pivot" / args.batch
    folder.mkdir(parents=True, exist_ok=False)
    sim.save(folder / "plan.json", dict(agent=sim.MODEL, user=sim.SIM, persona=sim.PERSONA,
             opening=sim.PORTFOLIO["opening"], motive=MOTIVE, base=sim.BASE, system=sim.ROLE,
             actions=ACTIONS, closing=sim.CLOSE, calls=CALLS))
    with tempfile.TemporaryDirectory(prefix="dg-pivot-state-") as tmp, patch.dict(
        os.environ, DRIFT_GUARD_HOME=tmp
    ), ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(run, folder, n) for n in (1, 2)]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
