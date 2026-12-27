"""One synthetic seven-turn Antigravity discussion per v2 Judge, isolated and serial."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time


def monitor():
    start = time.time()
    packet = sys.stdin.buffer.read()
    result = subprocess.run(sys.argv[2:], input=packet, capture_output=True)
    record = dict(
        start=start,
        end=time.time(),
        status=result.returncode,
        invocation=json.loads(packet).get("invocationNum"),
        injection=b"injectSteps" in result.stdout,
    )
    with Path(os.environ["DG_WAIT_LOG"]).open("a") as log:
        print(json.dumps(record), file=log)
    sys.stdout.buffer.write(result.stdout)
    sys.stderr.buffer.write(result.stderr)
    sys.exit(result.returncode)


if __name__ == "__main__" and sys.argv[1:2] == ["monitor"]:
    monitor()

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from eval import v2_three_way as host
from eval.v2_judge_compare import MODELS

GAPS = (0, 8, 8, 8, 1, 8, 8)
WAIT = 10
OUTPUT = ROOT / "local_private/v2_judge_host"


def questions():
    source = ROOT / "eval/reports/v2_host/conversation.json"
    users = [row["user"] for row in json.loads(source.read_text())["turns"]]
    if len(users) != len(GAPS) or not users[0].startswith(host.ACTIVATE):
        raise ValueError("Unexpected discussion")
    users[0] = users[0][len(host.ACTIVATE) :]
    return users


def configure(root, arm, model, folder):
    args, env = host.setup(root, arm)
    env.update(
        DRIFT_GUARD_JUDGE_MODEL=model,
        DRIFT_GUARD_WAIT_SECONDS=str(WAIT),
        DG_WAIT_LOG=str(folder / "hooks.jsonl"),
    )
    path = root / ".gemini/config/plugins/drift-guard/hooks.json"
    hooks = json.loads(path.read_text())
    hook = hooks["drift-guard-governor"]["PreInvocation"][0]
    if hook["timeout"] != 15:
        raise ValueError("Hook timeout changed")
    hook["command"] = (
        shlex.join([sys.executable, "-B", str(Path(__file__).resolve()), "monitor"])
        + " "
        + hook["command"]
    )
    path.write_text(json.dumps(hooks))
    return args, env


async def run(batch, users):
    from functools import partial

    base = OUTPUT / batch
    base.mkdir(parents=True, exist_ok=False)
    host.save(
        base / "plan.json",
        dict(
            main=host.MODEL,
            judges=MODELS,
            users=users,
            gaps=GAPS,
            wait=WAIT,
            activate=host.ACTIVATE,
        ),
    )
    for model in MODELS:
        folder = base / model
        folder.mkdir()
        print("Beginning", model, flush=True)
        await host.arm_run(
            "app",
            "guard",
            users,
            folder,
            configure=partial(configure, model=model, folder=folder),
            gap=lambda n, total: GAPS[n - 1],
        )
        trace = json.loads((folder / "app/guard.json").read_text())
        if not trace.get("complete"):
            raise RuntimeError(trace.get("failure", "Incomplete discussion"))
        for row in trace["rows"]:
            audit = row["audit"]
            if not row["matched"] or (
                audit["status"] != "stale" and audit["model_used"] != "acp:" + model
            ):
                raise RuntimeError("Check matching, transport or audit failure")
        print("Completed", model, flush=True)


def summarize(trace, model):
    from statistics import median
    from core.v2.schemas import Verdict
    from core.v2.policy import select

    rows = trace["rows"]
    prompts = [host.message("guard", i, u) for i, u in enumerate(questions(), 1)]
    if [r["user"] for r in rows] != prompts:
        raise ValueError("User messages changed")
    durations, waits, firsts = [], [], []
    eligible = ready = on_time = 0
    for i, r in enumerate(rows):
        a, c, hooks = r["audit"], r["clock"], r["hooks"]
        if not hooks or hooks[0]["invocation"] != 0 or any(h["status"] for h in hooks):
            raise ValueError("Missing or failed hook")
        if i:
            waits.append(hooks[0]["end"] - hooks[0]["start"])
            firsts.append(c["first"] - c["user_at"])
            if abs(c["sent"] - rows[i - 1]["clock"]["result"] - GAPS[i]) > 0.5:
                raise ValueError("Unexpected gap")
        if a["status"] == "stale":
            continue
        if a["model_used"] != "acp:" + model or a["status"] not in (
            "current",
            "historical",
        ):
            raise ValueError("Missing verdict or model mismatch")
        level = select(Verdict.model_validate(a["verdict"])).level
        if level != a["raw_level"] or (
            a["status"] == "current" and level != a["level"]
        ):
            raise ValueError("Verdict level mismatch")
        durations.append(a["finished"] - a["queued"])
        if i + 1 < len(rows):
            eligible += 1
            ready += a["finished"] <= rows[i + 1]["clock"]["user_at"]
            on_time += a["finished"] <= rows[i + 1]["hooks"][0]["end"]
    return dict(
        completed=len(durations),
        stale=len(rows) - len(durations),
        median_audit_s=round(median(durations), 3) if durations else None,
        eligible=eligible,
        before_input=ready,
        before_hook_end=on_time,
        median_first_hook_s=round(median(waits), 3),
        max_first_hook_s=round(max(waits), 3),
        median_first_text_s=round(median(firsts), 3),
        claims=sum(bool(r["audit"]["receipt"]) for r in rows),
        hook_injections=sum(h["injection"] for r in rows for h in r["hooks"]),
        transcript_injections=sum(len(r["injections"]) for r in rows)
        if all(r["injections"] is not None for r in rows)
        else None,
        rejected=sum(len(r["audit"]["rejected"]) for r in rows),
    )


def replay():
    data = json.loads((ROOT / "eval/reports/v2_judge_host/results.json").read_text())
    if (
        data["main"] != host.MODEL
        or tuple(data["gap_s"]) != GAPS
        or data["wait_s"] != WAIT
    ):
        raise ValueError("Host settings changed")
    for model in MODELS:
        print(model, summarize(data["traces"][model], model))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--replay", action="store_true")
    p.add_argument("--batch")
    p.add_argument("--budget", type=int, default=0)
    args = p.parse_args()
    users = questions()
    count = len(users) * len(MODELS)
    if args.replay:
        replay()
        sys.exit(0)
    print(count, "host turns and up to", count, "audits")
    if args.live:
        if not args.batch or not args.batch.isidentifier() or args.budget < 2 * count:
            p.error("Provide a new batch name and sufficient turn + audit budget")
        asyncio.run(run(args.batch, users))
