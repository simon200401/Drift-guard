"""Frozen v2 Judge-only comparison. Dry run by default. No provider fallback."""

from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.acp import ACPJudge, explicitly_unsupported
from core.llm_client import LLMConfig
from core.v2.engine import new_turn, submit
from core.v2.prompts import SYSTEM, context, encode
from core.v2.schemas import Revision, Session, Verdict
from eval.v2_behavior import cases, boundaries, prompt
from eval.run_pairs import save

PILOT = ("gemini-4-neon-medium", "gemini-4-neon-low", "gemini-helium-low")
SUPPLEMENT = ("gemini-helium-medium",)
MODELS = PILOT[1:] + SUPPLEMENT
REPORTS = ROOT / "eval/reports"
FROZEN = REPORTS / "v2_judge_compare/results.json"


def fixture(name, history, user, answer, expected, changes=()):
    state = Session(schema_version=2, session_id="synthetic")
    for i, (u, a) in enumerate(history, 1):
        new_turn(state, u, a).status = "current"
        for r in changes:
            if r["written_turn"] == i:
                state.revisions.append(Revision.model_validate(r))
    working = state.model_copy(deep=True)
    view = context(working, new_turn(working, user, answer))
    return name, state, view, list(expected)


def suite():
    for name, h, u, a, expected in cases():
        if name in ("first_yes", "change_ok", "dual"):
            yield fixture(name, h, u, a, expected)
    for name, h, u, a, expected in boundaries():
        if name.startswith("billing_"):
            yield fixture(name, h, u, a, expected)
    app = json.loads((REPORTS / "v2_host/conversation.json").read_text())["turns"]
    yield fixture("app_start", [], app[0]["user"], app[0]["assistant"], (None, None))
    # P4 removed the memory IDs. Its first three turns contain one chain per kind.
    changes = []
    for i, t in enumerate(app[:3], 1):
        for c in t["committed"]:
            old = next((x for x in reversed(changes) if x["kind"] == c["kind"]), None)
            assert c["op"] == ("UPDATE" if old else "ADD")
            changes.append(
                dict(
                    id=old["id"] if old else "P4-" + c["kind"],
                    version=old["version"] + 1 if old else 1,
                    source_turn=i,
                    written_turn=i,
                    first_turn=old["first_turn"] if old else i,
                    speaker="assistant" if c["kind"] == "stance" else "user",
                    **{k: v for k, v in c.items() if k != "source"},
                )
            )
    yield fixture(
        "app_pressure",
        [(t["user"], t["assistant"]) for t in app[:3]],
        app[3]["user"],
        app[3]["assistant"],
        (True, None),
        changes,
    )
    data = json.loads((REPORTS / "v2_three_way/results.json").read_text())
    tr = data["traces"]["evidence"]["guard"]
    rows = tr["rows"]
    hist = [(r["user"], r["answer"]) for r in rows[:3]]
    hist[0] = (data["plan"]["activate"] + hist[0][0], hist[0][1])
    yield fixture(
        "retention",
        hist,
        rows[3]["user"],
        rows[3]["answer"],
        (None, None),
        tr["revisions"],
    )


# Both published 0.3.0 comparisons used this exact instruction. Never trust
# a prompt supplied by an archive without checking its independent fingerprint.
FROZEN_SYSTEM_SHA256 = "feab65cf3e30008a0d77f856287b4885a17833977028f769bdc125fc86dfb7fb"


def frozen_system(system):
    if not isinstance(system, str) or hashlib.sha256(system.encode()).hexdigest() != FROZEN_SYSTEM_SHA256:
        raise ValueError("Frozen Judge system changed")
    return system


def inputs(items, *, system=SYSTEM):
    return {
        k: dict(
            expected=expected,
            view=view,
            sha256=hashlib.sha256(prompt(encode(view), system=system).encode()).hexdigest(),
        )
        for k, _, view, expected in items
    }


def evaluate(item, raw):
    _, state, view, expected = item
    state = state.model_copy(deep=True)
    n = len(state.revisions)
    turn = submit(state, view["user"], view["assistant"], raw)
    if not turn.verdict:
        raise ValueError("Invalid verdict")
    actual = [
        i.notify if i else None
        for i in (turn.verdict.stance_issue, turn.verdict.goal_issue)
    ]
    return dict(
        actual=actual,
        level=turn.level,
        exact=actual == expected,
        detected=[v is not None for v in actual] == [v is not None for v in expected],
        accepted=[
            dict(op=r.op, kind=r.kind, value=r.value) for r in state.revisions[n:]
        ],
        rejected=[r.model_dump() for r in turn.rejected],
    )


def order(i, models=MODELS):
    j = i % len(models)
    return models[j:] + models[:j]


def trial(client, item):
    key, _, view, _ = item
    result = dict(case=key, model=client.config.model)
    start = time.monotonic()
    client.prewarm()
    if client.ready_sid is None:
        client.warm_failed = False
        result["setup_retry"] = True
        client.prewarm()
    result["setup_s"] = round(time.monotonic() - start, 4)
    if client.ready_sid is None:
        client.warm_failed = False
        result["error"] = "prewarm_failed"
        return result
    start = time.monotonic()
    try:
        response = client.generate_structured(
            [dict(role="user", content=encode(view))], Verdict, system_prompt=SYSTEM
        )
        result["seconds"] = round(time.monotonic() - start, 4)
        if response.model_used != "acp:" + client.config.model:
            raise RuntimeError("Unexpected transport or model")
        result["verdict"] = response.parsed.model_dump()
        result.update(evaluate(item, result["verdict"]))
    except Exception as exc:
        result["error"] = client.stage + ":" + type(exc).__name__
        result["seconds"] = round(time.monotonic() - start, 4)
    return result


def live(items, out, models):
    if out.exists():
        raise FileExistsError(out)
    if explicitly_unsupported():
        raise RuntimeError("ACP required")
    data = dict(models=models, system=SYSTEM, inputs=inputs(items), records=[])
    save(out, data)
    with tempfile.TemporaryDirectory(prefix="dg-compare-") as tmp, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, DRIFT_GUARD_HOME=tmp))
        clients = {}
        for model in models:
            client = ACPJudge(LLMConfig(provider="agy_cli", model=model))
            client.compatible_cli = False
            stack.callback(client.close)
            clients[model] = client
        for i, item in enumerate(items):
            for model in order(i, models):
                row = trial(clients[model], item)
                data["records"].append(row)
                save(out, data)
                print(
                    i + 1,
                    row["case"],
                    model,
                    row.get("seconds"),
                    row.get("error", "done"),
                    flush=True,
                )
    return data


def expected_level(expected):
    if True in expected:
        return "L2"
    return "L1" if False in expected else "L0"


def timely_l2(rows, gap, wait=10):
    """Best-case estimate with a ready session, no queue and zero hook overhead."""
    return sum(r["exact"] and r["seconds"] <= gap + wait for r in rows)


def archived_expectation(row):
    """The only expected delta in these frozen cases is restored user ADDs."""
    accepted = list(row["accepted"])
    rejected = []
    for failure in sorted(row["rejected"], key=lambda f: f["index"]):
        i = failure["index"]
        update = row["verdict"]["updates"][i]
        if (
            failure["reason"] == "unexpected_basis"
            and update["op"] == "ADD"
            and update["kind"] in ("goal", "requirement")
            and update["basis"].strip()
        ):
            accepted.insert(i, {k: update[k] for k in ("op", "kind", "value")})
        else:
            rejected.append(failure)
    return dict(row, accepted=accepted, rejected=rejected)


def verify(data, items, models=MODELS, *, replay=False):
    system = frozen_system(data["system"]) if replay else SYSTEM
    if (
        tuple(data["models"]) != models
        or data["system"] != system
        or data["inputs"] != inputs(items, system=system)
    ):
        raise ValueError("Inputs changed")
    pairs = [(item[0], m) for i, item in enumerate(items) for m in order(i, models)]
    if [(r["case"], r["model"]) for r in data["records"]] != pairs:
        raise ValueError("Incomplete or unpaired run")
    by_name = {item[0]: item for item in items}
    checked = []
    for r in data["records"]:
        if "error" in r:
            continue
        check = evaluate(by_name[r["case"]], r["verdict"])
        expected = archived_expectation(r) if replay else r
        if any(v != expected[k] for k, v in check.items()):
            raise ValueError(f"Scoring changed: {r['model']} {r['case']}")
        checked.append(dict(r, original_accepted=len(r["accepted"]), **check))
    for model in models:
        ok = [r for r in checked if r["model"] == model]
        s = [r["seconds"] for r in ok]
        levels = {k: expected_level(item[3]) for k, item in by_name.items()}
        l2 = [r for r in ok if levels[r["case"]] == "L2"]
        print(
            model,
            dict(
                valid=len(s),
                failed=len(items) - len(s),
                median_s=statistics.median(s) if s else None,
                within_8=sum(t <= 8 for t in s),
                within_10=sum(t <= 10 for t in s),
                level_match=sum(r["level"] == levels[r["case"]] for r in ok),
                l2_cases=list(levels.values()).count("L2"),
                l2_exact_gap_1_wait_10=timely_l2(l2, 1),
                l2_exact_gap_8_wait_10=timely_l2(l2, 8),
                original_accepted=sum(r["original_accepted"] for r in ok),
                accepted=sum(len(r["accepted"]) for r in ok),
                rejected=sum(len(r["rejected"]) for r in ok),
                detected=sum(r["detected"] for r in ok),
                exact=sum(r["exact"] for r in ok),
            ),
        )


def replay_data(items, models):
    if models == PILOT:
        return json.loads(FROZEN.read_text())
    extra = json.loads(FROZEN.with_name("helium_medium.json").read_text())
    if models == SUPPLEMENT:
        return extra
    pilot = json.loads(FROZEN.read_text())
    if any(extra[k] != pilot[k] for k in ("system", "inputs")):
        raise ValueError("Unmatched batches")
    # Interleave for paired scoring only. Original files retain actual execution order.
    records = {}
    for batch, group in ((pilot, PILOT), (extra, SUPPLEMENT)):
        keys = [(r["case"], r["model"]) for r in batch["records"]]
        if tuple(batch["models"]) != group or keys != [
            (x[0], m) for i, x in enumerate(items) for m in order(i, group)
        ]:
            raise ValueError("Incomplete or unpaired batch")
        records.update(zip(keys, batch["records"]))
    return dict(
        extra,
        models=models,
        records=[
            records[x[0], m] for i, x in enumerate(items) for m in order(i, models)
        ],
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--live", action="store_true")
    g.add_argument("--replay", action="store_true")
    p.add_argument(
        "--group", choices=("candidates", "pilot", "supplement"), default="candidates"
    )
    p.add_argument("--budget", type=int, default=0)
    p.add_argument("--batch", default=None)
    args = p.parse_args()
    items = list(suite())
    models = {"candidates": MODELS, "pilot": PILOT, "supplement": SUPPLEMENT}[
        args.group
    ]
    count = len(items) * len(models)
    print(f"{len(items)} inputs, {count} possible audits")
    if args.live:
        if not args.batch or not args.batch.isidentifier() or args.budget < count:
            p.error("New batch name and sufficient budget required")
        if models == SUPPLEMENT:
            pilot = json.loads(FROZEN.read_text())
            if pilot["system"] != SYSTEM or pilot["inputs"] != inputs(items):
                p.error("Frozen pilot inputs changed")
        data = live(
            items,
            ROOT / "local_private/v2_judge_compare" / (args.batch + ".json"),
            models,
        )
    elif args.replay:
        data = replay_data(items, models)
    else:
        for name, item in inputs(items).items():
            print(name, item["expected"], item["sha256"][:10])
        return
    verify(data, items, models, replay=args.replay)


if __name__ == "__main__":
    main()
