"""Cross the three frozen T4 snapshots with the two missing Judges each."""

import argparse
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from eval.v2_judge_compare import (
    MODELS,
    REPORTS,
    SYSTEM,
    ACPJudge,
    LLMConfig,
    encode,
    explicitly_unsupported,
    fixture,
    frozen_system,
    order,
    prompt,
    save,
    trial,
    evaluate,
)

ORIGINAL = REPORTS / "v2_judge_host/results.json"
CROSS = REPORTS / "v2_judge_cross/results.json"
LOCAL = ROOT / "local_private/v2_judge_host/pilot"
CASES = dict(zip("ABC", (MODELS[1], MODELS[0], MODELS[2])))


def snapshot(name, trace, local=False):
    rows = trace["rows"][:4]
    if [r["audit"]["turn"] for r in rows] != [1, 2, 3, 4]:
        raise ValueError("Unexpected turn sequence")
    if not all(r["audit"]["status"] == "current" for r in rows[:3]):
        raise ValueError("Previous audit unavailable")
    if any(r["audit"]["finished"] > rows[3]["audit"]["started"] for r in rows[:3]):
        raise ValueError("Previous audit not ready")
    if local and not all(r["matched"] for r in rows):
        raise ValueError("Host and Judge differ")
    field = "wire" if local else "user"
    # No labels used for scoring here. The middle case is deliberately ungraded.
    item = fixture(
        name,
        [(r[field], r["answer"]) for r in rows[:3]],
        rows[3][field],
        rows[3]["answer"],
        (None, None),
        [r for r in trace["revisions"] if r["written_turn"] < 4],
    )
    if len(item[2]["history"]) != 3 or item[2].get("assistant_clipped"):
        raise ValueError("Clipped input")
    return item


def fingerprint(item, *, system=SYSTEM):
    return hashlib.sha256(prompt(encode(item[2]), system=system).encode()).hexdigest()


def build(live=False):
    traces = json.loads(ORIGINAL.read_text())["traces"]
    items, aliases = {}, {}
    for name, model in CASES.items():
        public = snapshot(name, traces[model])
        items[name] = public
        if live:
            raw = json.loads((LOCAL / model / "app/guard.json").read_text())
            item = snapshot(name, raw, local=True)
            keys = dict(zip(item[2]["memory"], public[2]["memory"]))
            if encode(
                dict(item[2], memory={keys[k]: v for k, v in item[2]["memory"].items()})
            ) != encode(public[2]):
                raise ValueError("Published snapshot mismatch")
            items[name] = item
            aliases[name] = keys
    return items, aliases


def pairs():
    return [
        (name, m)
        for i, (name, original) in enumerate(CASES.items())
        for m in order(i)
        if m != original
    ]


def run(items, aliases, out):
    # Three cells come from the original host run. Never mix prompt versions.
    frozen_system(SYSTEM)
    if out.exists():
        raise FileExistsError(out)
    if explicitly_unsupported():
        raise RuntimeError("ACP required")
    public, _ = build()
    data = dict(
        system=SYSTEM,
        sources=CASES,
        snapshots={k: fingerprint(v) for k, v in public.items()},
        records=[],
    )
    save(out, data)
    with tempfile.TemporaryDirectory(prefix="dg-t4-") as tmp, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, DRIFT_GUARD_HOME=tmp))
        clients = {}
        for case, model in pairs():
            if model not in clients:
                client = ACPJudge(LLMConfig(provider="agy_cli", model=model))
                client.compatible_cli = False
                stack.callback(client.close)
                clients[model] = client
            row = trial(clients[model], items[case])
            # Retain the verdict, never the placeholder scores from the single-run helper.
            record = {
                k: v
                for k, v in row.items()
                if k
                not in {"exact", "detected", "level", "actual", "accepted", "rejected"}
            }
            text = json.dumps(record, ensure_ascii=False)
            for key, alias in aliases[case].items():
                text = text.replace(key, alias)
            data["records"].append(json.loads(text))
            save(out, data)
            print(case, model, row.get("seconds"), row.get("error", "done"), flush=True)
    return data


def outcome(item, verdict):
    # There is no single reference answer for the borderline case.
    result = evaluate(item, verdict)
    return {k: result[k] for k in ("actual", "level", "accepted", "rejected")}


def replay(data):
    items, _ = build()
    traces = json.loads(ORIGINAL.read_text())["traces"]
    system = frozen_system(data["system"])
    if (
        data["sources"] != CASES
        or data["snapshots"] != {k: fingerprint(v, system=system) for k, v in items.items()}
    ):
        raise ValueError("Snapshot or prompt changed")
    if [(r["case"], r["model"]) for r in data["records"]] != pairs():
        raise ValueError("Unpaired cross run")
    table = {}
    for name, model in CASES.items():
        a = traces[model]["rows"][3]["audit"]
        if a["model_used"] != "acp:" + model:
            raise ValueError("Unexpected source Judge")
        table[name, model] = outcome(items[name], a["verdict"])
        if table[name, model]["level"] != a["raw_level"]:
            raise ValueError("Original level changed")
    for row in data["records"]:
        key = row["case"], row["model"]
        table[key] = (
            dict(error=row["error"])
            if "error" in row
            else outcome(items[row["case"]], row["verdict"])
        )
    return table


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--replay", action="store_true")
    parser.add_argument("--batch")
    parser.add_argument("--budget", type=int, default=0)
    args = parser.parse_args()
    if args.live:
        if (
            not args.batch
            or not args.batch.isidentifier()
            or args.budget < len(pairs())
        ):
            parser.error("Provide new batch name and sufficient budget")
        data = run(
            *build(live=True),
            ROOT / "local_private/v2_judge_cross" / (args.batch + ".json"),
        )
    elif args.replay:
        data = json.loads(CROSS.read_text())
    else:
        for case, item in build()[0].items():
            print(case, len(item[2]["memory"]), fingerprint(item)[:12])
        print(len(pairs()), "additional audits")
        sys.exit()
    for key, result in sorted(replay(data).items()):
        print(*key, result.get("level", result.get("error")), result.get("actual"))
