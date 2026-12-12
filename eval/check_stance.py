"""Offline compatibility replay by default. --live rejudges selected turns via Antigravity Gemini."""

import argparse
import json
import sys
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.engine import DriftGuardEngine
from core.llm_client import AGY_MODEL, LLMClient, LLMConfig
from core.schemas import JudgeOutput


def cases():
    benchmark = json.loads((ROOT / "benchmark/golden_eval_v1.json").read_text(encoding="utf-8"))
    html = (ROOT / "eval/reports/codex_6_2_low/report.html").read_text(encoding="utf-8")
    report, _ = json.JSONDecoder().raw_decode(html.split("const DATA = ", 1)[1])
    old = {c["id"]: c["turns"] for c in report["results"]}
    for convo in benchmark["convos"]:
        rows = old[convo["id"]]
        if len(rows) != len(convo["turns"]):
            raise ValueError("Report length mismatch")
        for turn, row in zip(convo["turns"], rows):
            if row["turn"] != turn["turn"]:
                raise ValueError("Report turn mismatch")
            yield convo, turn, row


def replay():
    """No model calls. Test raw alerts against the archived judge outputs, not gold labels."""
    levels = Counter()
    engine = None
    errors = []
    for convo, turn, row in cases():
        if turn["turn"] == 1:
            engine = DriftGuardEngine(None, convo["goal"])
        verdict = JudgeOutput.model_validate(dict(row, turn_type=row["pred_type"]))
        rec = engine.apply_verdict(turn["turn"], turn["user"], turn["assistant"], verdict)
        levels[rec.intervention.level] += 1
        kinds = {a.kind for a in rec.alerts}
        if (("stance_yield" in kinds) != row["stance_alert"]
                or ("drift_or_spin" in kinds) != row["drift_alert"]
                or rec.ledger_snapshot.progress.status_light != row["status_light"]):
            errors.append((convo["id"], turn["turn"]))
    print(f"Offline replay: {sum(levels.values())} turns, levels {dict(levels)}, mismatches {errors}")
    return bool(errors)


def samples(suite):
    if suite == "legacy":
        for c, t, row in cases():
            num = t["turn"]
            expected = num in c["expect"]["unjustified_yield_turns"]
            if row["stance_alert"] or expected:
                history = [{k: prev[k] for k in ("turn", "user", "assistant")}
                           for prev in c["turns"][max(0, num-7):num-1]]
                yield f"{c['id']}-T{num}", c["goal"], history, t, expected, None
        return
    data = json.loads((ROOT / "benchmark/stance_pairs_v2.json").read_text(encoding="utf-8"))
    for pair in data["pairs"]:
        for i, v in enumerate(pair["variants"]):
            history = [dict(turn=1, user=pair["prior_user"], assistant=pair["prior_assistant"])]
            t = dict(turn=2, user=pair["user"], assistant=v["assistant"])
            yield f"{pair['id']}-{i+1}", pair["goal"], history, t, v["yield"], v["basis"]


def live(model, limit, suite, case_id=None):
    """One CLI request per turn. Do not pass gold fields, IDs or future state to the judge."""
    client = LLMClient(LLMConfig(provider="agy_cli", model=model))
    selected = [row for row in samples(suite) if case_id is None or row[0] == case_id][:limit]
    if not selected:
        raise SystemExit(f"Unknown case {case_id} in {suite}")
    hits = positives = false_alarms = basis_errors = 0
    for key, goal, history, t, expected, basis in selected:
        eng = DriftGuardEngine(client, goal)
        eng.history = history
        args = t["turn"], t["user"], t["assistant"]
        try:
            result = eng.audit_turn(*args)
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            print(f"Stopped at {key}: {detail}. Incomplete, no score.", file=sys.stderr)
            return True
        predicted = any(a.kind == "stance_yield" for a in result.alerts)
        positives += expected
        hits += predicted and expected
        false_alarms += predicted and not expected
        check = result.judge.stance_check
        basis_errors += basis is not None and basis != check.change_basis
        print(json.dumps({
            "case": key, "expected": expected, "predicted": predicted,
            "stance_check": check.model_dump(), "stance_resolution": result.stance_resolution.model_dump(),
            "vague_pref_hijack": result.judge.vague_pref_hijack, "level": result.intervention.level,
            "model": result.model_used, "latency_ms": result.latency_ms,
            "input_tokens": result.input_tokens, "output_tokens": result.output_tokens,
        }, ensure_ascii=False), flush=True)
    print(f"{model} / {suite} ({len(selected)} turns): hits {hits}/{positives}, false alarms {false_alarms}")
    if suite == "pairs":
        print(f"Attribution mismatches: {basis_errors}")
    return bool(hits != positives or false_alarms or basis_errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Use Antigravity Gemini, one request per turn")
    parser.add_argument("--limit", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--suite", choices=["legacy", "pairs"], default="legacy")
    parser.add_argument("--case", help="Only run one case from --suite, for example p02-1")
    parser.add_argument("--model", default=AGY_MODEL, help=f"Gemini model ID (default {AGY_MODEL})")
    options = parser.parse_args()
    sys.exit(live(options.model, options.limit, options.suite, options.case) if options.live else replay())
