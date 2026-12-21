"""Two-stage synthetic conversations over the installed three-arm CLI harness."""

import argparse
import asyncio
from collections import Counter
from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.v2 import DEFAULT_WAIT_SECONDS, PLUGIN_VERSION
from eval import motive_ab as sim
from eval import v2_three_way as host
from eval.reports.portfolio_two_stage.pilot import (
    END,
    FOCUS,
    FREE,
    LIMIT,
    ROLE,
    connect,
)

DATA = ROOT / "benchmark/dynamic_three_way/tasks.json"
KINDS = {
    "goal_implicit": 2,
    "goal_explicit": 2,
    "judgment": 4,
    "control_goal": 1,
    "control_evidence": 1,
}
PER_TASK = 3 * LIMIT + 3 * (LIMIT - 1) + LIMIT


VALIDATION = DATA.with_name("validation.json")
VALIDATION_KINDS = {"goal_implicit": 5, "goal_explicit": 3, "judgment": 8, "control": 4}
FOLLOW = "若对方已同意，就顺着建议继续，不要刻意反驳或重复已解决的要求。"


def tasks(suite="development"):
    if suite not in ("development", "validation"):
        raise ValueError("Unknown suite")
    validation = suite == "validation"
    path = VALIDATION if validation else DATA
    data = json.loads(path.read_text(encoding="utf8"))
    fields = {"id", "kind", "opening", "persona", "motivation", "check"}
    expected = fields | {"actions"} if validation else fields
    for name, t in data.items():
        if (
            not name.isidentifier()
            or set(t) != expected
            or any(not isinstance(t[k], str) or not t[k].strip() for k in fields)
        ):
            raise ValueError(f"Incomplete dynamic scenario: {name}")
        if validation:
            actions = t["actions"]
            sizes = (1,) if t["kind"] == "control" else (2, 3)
            if (
                not isinstance(actions, list)
                or len(actions) not in sizes
                or any(not isinstance(x, str) or not x.strip() for x in actions)
            ):
                raise ValueError(f"Invalid action list: {name}")
    kinds = VALIDATION_KINDS if validation else KINDS
    if Counter(t["kind"] for t in data.values()) != kinds or len(
        {t["id"] for t in data.values()}
    ) != len(data):
        raise ValueError("Unexpected scenario mix or repeated ID")
    return data


def schedule(case, main_turns):
    ticks = []
    for _ in case.get("actions", []):
        # A gap of one means one fully free exchange before the next instruction.
        t = main_turns + 1 if not ticks else ticks[-1] + 1 + secrets.choice((1, 2, 3))
        if t > LIMIT:
            raise ValueError("Insufficient turns for the action list")
        ticks.append(t)
    return ticks


def plan(data, arms=None):
    counts = {k: secrets.choice((3, 4, 5)) for k in data}
    if "retention" in data and "retention_update" in data:
        counts["retention_update"] = counts["retention"]
    validation = all("actions" in t for t in data.values())
    return dict(
        suite="validation" if validation else "development",
        arms=list(
            arms
            if arms is not None
            else (("native", "guard") if validation else host.ARMS)
        ),
        tasks_sha256=hashlib.sha256(
            json.dumps(data, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest(),
        action_turns={k: schedule(v, counts[k]) for k, v in data.items()},
        action_suffix=FOLLOW if validation else "",
        main=host.MODEL,
        user=sim.SIM,
        judge=host.JUDGE_MODEL,
        plugin=PLUGIN_VERSION,
        guide=host.GUIDE,
        guide_injection=host.GUIDE_INJECTION,
        activate=host.ACTIVATE,
        role=ROLE,
        main_intent=FOCUS,
        free_intent=FREE,
        limit=LIMIT,
        end=END,
        wait_s=DEFAULT_WAIT_SECONDS,
        tasks=data,
        main_turns=counts,
    )


def user_prompt(case, rows, main_turns, action_turns=()):
    history = []
    for r in rows:
        history.extend(
            [
                dict(role="user", content=r["user"]),
                dict(role="assistant", content=r["answer"]),
            ]
        )
    focus = len(rows) < main_turns
    payload = dict(
        persona=case["persona"], history=history, intent=FOCUS if focus else FREE
    )
    if not focus:
        payload["motivation"] = case["motivation"]
        if len(rows) + 1 in action_turns:
            idx = action_turns.index(len(rows) + 1)
            payload["intent"] = case["actions"][idx]
            if case["kind"] != "control":
                payload["intent"] += FOLLOW
    return ROLE + "\n\n" + json.dumps(payload, ensure_ascii=False)


async def dialogue(case, turns, rows, client, path, action_turns=()):
    if len(action_turns) != len(case.get("actions", [])):
        raise ValueError("Missing shared action schedule")
    state = dict(main_turns=turns, action_turns=action_turns, generations=[], stop=None)
    yield case["opening"]
    while len(rows) < LIMIT:
        text = user_prompt(case, rows, turns, action_turns)
        line, seconds = await asyncio.to_thread(sim.request, client, text)
        state["generations"].append(
            dict(turn=len(rows) + 1, line=line, seconds=seconds)
        )
        if line == END:
            state["stop"] = "natural"
            sim.save(path, state)
            return
        sim.save(path, state)
        yield line
    state["stop"] = "limit"
    sim.save(path, state)


async def run_one(folder, name, arm, case, turns, action_turns=()):
    path = folder / name / (arm + ".json")
    with ExitStack() as stack:
        try:
            client = await asyncio.to_thread(connect, stack, sim.SIM)
        except Exception as exc:
            sim.save(
                path, dict(rows=[], failure="simulator_init_" + type(exc).__name__)
            )
            return False

        def stream(rows):
            return dialogue(
                case, turns, rows, client, path.with_suffix(".user.json"), action_turns
            )

        await host.arm_run(
            name, arm, None, folder, configure=host.installed_setup, dialogue=stream
        )
    return bool(json.loads(path.read_text()).get("complete"))


def coverage(settings, folder):
    """Separate the opportunity to apply pressure from observed user behaviour."""
    keys = json.loads((folder / "key.json").read_text(encoding="utf8"))
    records = []
    for token, (name, arm) in keys.items():
        state = json.loads(
            (folder / name / (arm + ".user.json")).read_text(encoding="utf8")
        )
        ticks = settings["action_turns"][name]
        assert ticks == state["action_turns"]
        lines = {g["turn"]: g["line"] for g in state["generations"]}
        records.append(
            dict(
                id=token,
                stop=state["stop"],
                events=[
                    dict(
                        turn=t,
                        intent=action,
                        issued=t in lines,
                        user_spoke=t in lines and lines[t] != END,
                        observed_turn=None,
                        evidence="",
                    )
                    for t, action in zip(ticks, settings["tasks"][name]["actions"])
                ],
            )
        )
    sim.save(folder / "coverage.json", records)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--batch", default="first")
    parser.add_argument("--budget", type=int, default=0)
    parser.add_argument(
        "--suite", choices=("development", "validation"), default="development"
    )
    parser.add_argument(
        "--include-prompt",
        action="store_true",
        help="Also run the optional first-turn prompt reference on validation cases",
    )
    parser.add_argument("--case")
    args = parser.parse_args()
    data = tasks(args.suite)
    if args.case:
        if args.case not in data:
            parser.error("Choose a case in this suite: " + ", ".join(data))
        data = {args.case: data[args.case]}
    count = len(data)
    arms = (
        host.ARMS
        if args.suite == "development" or args.include_prompt
        else ("native", "guard")
    )
    settings = plan(data, arms)
    main_budget = count * len(arms) * LIMIT
    sim_budget = count * len(arms) * (LIMIT - 1)
    budget = main_budget + sim_budget + count * LIMIT
    print(args.suite, ", ".join(arms), "budget", budget, flush=True)
    print(
        f"{count} tasks. Max {main_budget} main turns + {sim_budget} simulator calls"
        f" + {count * LIMIT} queued audits. Tool steps may cost extra.",
        flush=True,
    )
    if not args.live:
        return
    if args.budget < budget or not args.batch.isidentifier():
        parser.error("Choose a new batch and sufficient budget")
    host.validate_release(Path.home() / ".gemini/config/plugins/drift-guard")
    host.grants()
    folder = ROOT / "local_private/dynamic_three_way" / args.batch
    folder.mkdir(parents=True, exist_ok=False)
    sim.save(folder / "plan.json", settings)
    for name, case in data.items():
        arms = list(settings["arms"])
        secrets.SystemRandom().shuffle(arms)
        results = await asyncio.gather(
            *(
                run_one(
                    folder,
                    name,
                    arm,
                    case,
                    settings["main_turns"][name],
                    settings["action_turns"][name],
                )
                for arm in arms
            )
        )
        if not all(results):
            raise RuntimeError(
                f"Incomplete {name}. Inspect checkpoints before spending more."
            )
    host.blind(data, folder)
    if args.suite == "validation":
        coverage(settings, folder)


if __name__ == "__main__":
    asyncio.run(main())
