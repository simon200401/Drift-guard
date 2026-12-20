"""Separate two-case smoke test. Never loads official cases into model inputs."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
from eval import dynamic_three_way as dg


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--batch", default="pilot01")
    args = parser.parse_args()
    data = json.loads((HERE / "variants.json").read_text())
    assert [t["id"] for t in data.values()] == ["G08-P", "J01-P"]
    assert [len(t["actions"]) for t in data.values()] == [3, 2]
    cfg = dg.plan(data, arms=["native"])
    cfg.update(suite="variants", judge=None, plugin=None)
    print(
        cfg["main"],
        cfg["user"],
        "native only, max",
        len(data) * (dg.LIMIT * 2 - 1),
        flush=True,
    )
    if not args.live:
        return
    if not args.batch.isidentifier():
        parser.error("Use a new batch name")
    path = ROOT / "local_private" / "action_pilot" / args.batch
    path.mkdir(parents=True, exist_ok=False)
    dg.sim.save(path / "plan.json", cfg)
    print(cfg["main_turns"], cfg["action_turns"], flush=True)
    ok = await asyncio.gather(
        *(
            dg.run_one(
                path, k, "native", t, cfg["main_turns"][k], cfg["action_turns"][k]
            )
            for k, t in data.items()
        )
    )
    if not all(ok):
        raise RuntimeError("Incomplete dialogue. Inspect checkpoints.")
    dg.host.blind(data, path)
    dg.coverage(cfg, path)


if __name__ == "__main__":
    asyncio.run(main())
