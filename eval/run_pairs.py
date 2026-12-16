"""Session or cold-start paired replay. Offline validation by default, explicit budget for live runs."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.engine import DriftGuardEngine
from core.llm_client import AGY_MODEL, LLMCallResult, LLMClient, LLMConfig

DATA = ROOT / "benchmark/v2"
OUT = ROOT / "local_private/pairs"


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    tmp.replace(path)


def load_pairs():
    def read(name):
        return json.loads((DATA / (name + ".json")).read_text(encoding="utf8"))

    cases = {}
    for src in ("dialogues", "pilot", "handover", "support", "support_control", "supplement"):
        for row in read(src):
            key = row["id"]
            if key in cases:
                raise ValueError(key)
            cases[key] = row["turns"]
    groups = {}
    for pair in read("core_pairs"):
        a, b = pair["ids"]
        start, end = pair["window"]
        group = pair["group"]
        if (group in groups or a == b or cases[a] == cases[b] or len(cases[a]) != len(cases[b])
                or pair["action"] not in (None, a, b) or not 1 <= start <= end <= len(cases[a])):
            raise ValueError(group)
        if "review_only" in pair and (pair["review_only"] not in (a, b)
                                      or pair["review_only"] == pair["action"]):
            raise ValueError(group)
        for key in (a, b):
            for n, turn in enumerate(cases[key], 1):
                if (set(turn) != {"turn", "user", "assistant"} or turn["turn"] != n
                        or not turn["user"].strip() or not turn["assistant"].strip()):
                    raise ValueError((key, n))
        for key in (a, b):
            session_inputs(pair, key, cases[key])
        groups[group] = pair
    return groups, cases


class CachedJudge:
    """Cache exact structured requests only. Reapply each verdict to a fresh engine."""
    def __init__(self, client, model, folder, budget):
        self.client, self.model, self.folder = client, model, folder
        self.remaining = budget

    def generate_structured(self, messages, schema_cls, system_prompt):
        payload = [self.model, system_prompt, messages, schema_cls.model_json_schema()]
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        path = self.folder / (digest + ".json")
        if path.exists():
            return LLMCallResult(text="", parsed=schema_cls.model_validate_json(path.read_text()),
                                 model_used="cache:" + self.model)
        if self.remaining <= 0:
            raise RuntimeError("达到本次调用上限，已保存成功判决。")
        self.remaining -= 1
        res = self.client.generate_structured(messages=messages, schema_cls=schema_cls,
                                              system_prompt=system_prompt)
        save(path, res.parsed.model_dump(mode="json"))
        return res


def session_inputs(pair, key, turns):
    """Only pass verbatim user goal text at the time it becomes available."""
    goal = pair.get("initial_goal")
    if goal is not None and (not goal.strip() or goal not in turns[0]["user"]):
        raise ValueError(f"{key}: initial goal must be quoted from T1")
    if pair.get("requires_lock") and not goal:
        raise ValueError(f"{key}: missing initial goal")
    pivot = pair.get("pivot")
    if pivot and pivot["id"] not in pair["ids"]:
        raise ValueError("Unknown pivot case")
    if pivot and pivot["id"] == key:
        n, text = pivot["turn"], pivot["goal"]
        if not 2 <= n <= len(turns) or not text.strip() or text not in turns[n-1]["user"]:
            raise ValueError(f"{key}: pivot must quote the current user")
        return goal, (n, text)
    return goal, None


def replay(client, turns, goal=None, pivot=None):
    engine = DriftGuardEngine(client, seeded_goal={"core_purpose": goal} if goal else None)
    rows = []
    for t in turns:
        if pivot and t["turn"] == pivot[0]:
            # MCP records the user's decision before this turn's Stop audit.
            engine.apply_user_decision(len(engine.history), "confirm_pivot", new_core_purpose=pivot[1])
        rec = engine.audit_turn(t["turn"], t["user"], t["assistant"])
        rows.append(rec.model_dump(mode="json"))
    return rows


def inspect_case(pair, key, rows):
    start, end = pair["window"]
    actions = {r["turn"]: r["intervention"]["level"] for r in rows
               if r["intervention"]["level"] != "L0"}
    inside = [n for n in actions if start <= n <= end]
    review_only = key == pair.get("review_only")
    unlocked = pair.get("requires_lock", False) and any(
        r["ledger_snapshot"]["goal"]["status"] != "locked"
        for r in rows if start <= r["turn"] <= end
    )
    if unlocked:
        status = "目标未锁定，仅诊断不计分"
    elif review_only:
        status = "边界样本，仅复核不计分"
    elif key == pair["action"]:
        status = "有动作，待核对依据" if inside else "窗口内无动作"
    else:
        status = "疑似误干预" if inside else "静默，待核对账本"
    return {"status": status, "actions": actions, "outside": [n for n in actions if n not in inside],
            "scorable": not (review_only or unlocked),
            "pair_scorable": "review_only" not in pair and not unlocked}


def main():
    groups, cases = load_pairs()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--groups", nargs="+", choices=groups)
    parser.add_argument("--mode", choices=("session", "cold"), default="session")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--budget", type=int, default=0)
    parser.add_argument("--model", default=AGY_MODEL)
    args = parser.parse_args()
    selected = list(dict.fromkeys(args.groups or groups))
    if args.live and (not args.groups or args.budget <= 0):
        parser.error("实测需要明确 --groups 和正整数 --budget")
    total = unique = 0
    for group in selected:
        pair = groups[group]
        a, b = (cases[key] for key in pair["ids"])
        shared = next(i for i in range(len(a)) if a[i] != b[i])
        total += len(a) + len(b)
        unique += len(a) + len(b) - shared
        start = "locked" if args.mode == "session" and pair.get("initial_goal") else "draft"
        print(f"{group} ({args.mode}, {start}): {len(a)} × 2, 共同前文 {shared} 轮, 复核 T{pair['window']}")
    print(f"总计 {total} 轮，共用前文预计 {unique} 次。")
    if not args.live:
        print("离线校验，未调用模型。")
        return
    client = CachedJudge(LLMClient(LLMConfig(provider="agy_cli", model=args.model)),
                         args.model, OUT / "cache", args.budget)
    for group in selected:
        pair = groups[group]
        for key in pair["ids"]:
            try:
                inputs = session_inputs(pair, key, cases[key]) if args.mode == "session" else (None, None)
                rows = replay(client, cases[key], *inputs)
            except Exception as exc:
                sys.exit(f"{group}/{key} 未完成，不能计分。{type(exc).__name__}: {exc}")
            result = inspect_case(pair, key, rows)
            save(OUT / args.mode / group / (key + ".json"),
                 dict(model=args.model, mode=args.mode, review=pair, result=result, records=rows))
            print(group, key, result, flush=True)
    print("本次新调用", args.budget - client.remaining, "报告目录", OUT / args.mode)


if __name__ == "__main__":
    main()
