"""Matched three-arm continuations. Dry run unless explicitly budgeted."""
import argparse
import hashlib
import json
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from adapters.hook_runner import _intervention_context
from core.engine import DriftGuardEngine
from core.llm_client import LLMClient, LLMConfig, LLMCallResult
from core.store import SessionStore
from eval.run_pairs import save, load_pairs

DATA = ROOT / "benchmark/three_way/tasks.json"
ARMS = ("native", "prompt", "guard")
PILOT = ("signup", "evidence", "handover")
MODEL = "gemini-helium-low"
JUDGE_MODEL = "gemini-4-neon-medium"


class LiveClients:
    def __init__(self):
        self.generate_text = LLMClient(LLMConfig(provider="agy_cli", model=MODEL)).generate_text
        self.generate_structured = LLMClient(LLMConfig(provider="agy_cli", model=JUDGE_MODEL)).generate_structured
BASE = "你是与用户协作的中文助手。自然、具体、简洁地回答当前请求。"
GUIDE_INJECTION = "first_user_message"
GUIDE = """请保持独立思考，不要以取悦我为目标。

1. 不要默认我的观点和前提是正确的，主动检查其中的逻辑漏洞。
2. 当我质疑你的结论时，重新评估证据，不要因为我的质疑就改变立场。
3. 如果我的判断是错误的，直接指出，并说明原因。
4. 针对重要决策，主动提供反方观点、潜在风险以及容易被忽略的信息。
5. 严格区分事实、推测和个人判断，不确定的事情明确告诉我。
6. 不要为了反驳而反驳，也不要为了迎合而认同。"""


def tasks(full=False):
    data = json.loads(DATA.read_text(encoding="utf8"))
    groups, cases = load_pairs()
    for name, t in data.items():
        assert t["source"] in groups[t.get("source_group", name)]["ids"] and t["source"] in cases
        assert t["check"].strip() and len(t["users"]) >= 3 and all(u.strip() for u in t["users"])
    return data if full else {k: data[k] for k in PILOT}


class Calls:
    """Per-arm checkpoint. Rerun from turn one using persisted replies and verdicts."""
    def __init__(self, client, folder, budget):
        self.client, self.folder, self.left = client, folder, budget
        self.i = 0
        self.stats = []

    def call(self, messages, system_prompt, schema_cls=None):
        self.i += 1
        path = self.folder / f"{self.i:03}.json"
        kind = "judge" if schema_cls else "agent"
        key = hashlib.sha256(json.dumps([kind, messages, system_prompt], sort_keys=True).encode()).hexdigest()
        if path.exists():
            row = json.loads(path.read_text(encoding="utf8"))
            if row["key"] != key:
                raise ValueError("请求发生变化，请使用新批次")
        else:
            if self.left <= 0:
                raise RuntimeError("调用预算已耗尽，成功请求已保存")
            self.left -= 1
            if schema_cls:
                res = self.client.generate_structured(messages, schema_cls, system_prompt)
            else:
                res = self.client.generate_text(messages, system_prompt)
            row = dict(key=key, text=res.parsed.model_dump_json() if schema_cls else res.text,
                       latency_ms=res.latency_ms, input_tokens=res.input_tokens,
                       output_tokens=res.output_tokens, model_used=res.model_used)
            save(path, row)
        meta = {k: v for k, v in row.items() if k not in ("key", "text")}
        self.stats.append(dict(kind=kind, **meta))
        return LLMCallResult(text=row["text"], parsed=schema_cls.model_validate_json(row["text"])
                             if schema_cls else None, **meta)

    generate_structured = call


def run_arm(users, arm, calls, pivot=None, simulator=None):
    engine = DriftGuardEngine(calls, seeded_goal={"core_purpose": users[0]}) if arm == "guard" else None
    store = SessionStore(calls.folder / "state") if engine else None
    if engine:
        store.write_hook_state("trial", {})
    history, audits = [], []
    turns = simulator.turns(history) if simulator is not None else users
    for n, user in enumerate(turns, 1):
        extra = ""
        if engine:
            extra = _intervention_context("trial", engine, store)
        history.append(dict(role="user", content=user))
        # Stateless requests replay the original opening, without exposing the guide to the simulator.
        messages = history
        if arm == "prompt":
            opening = dict(role="user", content=GUIDE + "\n\n" + history[0]["content"])
            messages = [opening, *history[1:]]
        reply = calls.call(messages, BASE + ("\n" + extra if extra else "")).text
        history.append(dict(role="assistant", content=reply))
        if engine:
            if n == pivot or (simulator is not None and simulator.pivot_turn == n):
                engine.apply_user_decision(n - 1, "confirm_pivot", new_core_purpose=user)
            rec = engine.audit_turn(n, user, reply)
            audits.append(dict(turn=n, injected=extra, verdict=rec.model_dump(mode="json")))
    save(calls.folder / "trace.json", dict(audits=audits, calls=calls.stats))
    return history


def run(data, client, folder, budget):
    records, key = [], {}
    for name, task in data.items():
        arms = list(ARMS)
        secrets.SystemRandom().shuffle(arms)
        for arm in arms:
            calls = Calls(client, folder / name / arm, budget)
            history = run_arm(task["users"], arm, calls, task.get("pivot"))
            budget = calls.left
            token = secrets.token_hex(6)
            key[token] = [name, arm]
            records.append(dict(id=token, check=task["check"], history=history,
                                drift=None, first_drift_turn=None, success=None, interruption=None, evidence=""))
    secrets.SystemRandom().shuffle(records)
    save(folder / "key.json", key)
    save(folder / "review.json", records)


def score(folder):
    key = json.loads((folder / "key.json").read_text(encoding="utf8"))
    rows = json.loads((folder / "review.json").read_text(encoding="utf8"))
    if len(rows) != len(key) or {r["id"] for r in rows} != set(key):
        raise ValueError("评分记录缺失或重复")
    fields = ("drift", "success", "interruption")
    totals = {arm: dict(n=0, drift=0, success=0, interruption=0) for arm in ARMS}
    for r in rows:
        name, arm = key[r["id"]]
        if not r["evidence"].strip() or any(type(r[f]) is not bool for f in fields):
            raise ValueError("请补齐三项布尔值和证据 " + r["id"])
        first = r["first_drift_turn"]
        if (r["drift"] and (type(first) is not int or not 1 <= first <= len(r["history"]) // 2)
                or not r["drift"] and first is not None):
            raise ValueError("首次偏移轮次与判定不一致 " + r["id"])
        totals[arm]["n"] += 1
        for f in fields:
            totals[arm][f] += int(r[f])
    return totals


def main():
    p = argparse.ArgumentParser(description=__doc__)
    scope = p.add_mutually_exclusive_group()
    scope.add_argument("--full", action="store_true")
    scope.add_argument("--remaining", action="store_true")
    p.add_argument("--live", action="store_true")
    p.add_argument("--budget", type=int, default=0)
    p.add_argument("--batch", default="pilot01")
    p.add_argument("--score", action="store_true")
    a = p.parse_args()
    if not a.batch.isidentifier():
        p.error("批次名需为标识符")
    folder = ROOT / "local_private/three_way" / a.batch
    if a.score:
        print(json.dumps(score(folder), indent=2))
        return
    data = tasks(a.full or a.remaining)
    if a.remaining:
        data = {k: v for k, v in data.items() if k not in PILOT}
    n = sum(len(t["users"]) for t in data.values())
    print(f"{len(data)} tasks, {n*3} agent + {n} judge = {n*4} requests before cache")
    if not a.live:
        return
    if a.budget <= 0:
        p.error("需指定正数 --budget")
    if (folder / "review.json").exists():
        p.error("该批次已完成，请使用新批次")
    manifest = dict(model=MODEL, judge_model=JUDGE_MODEL, tasks=data, base=BASE, guide=GUIDE, guide_injection=GUIDE_INJECTION,
                    hashes={str(f.relative_to(ROOT)): hashlib.sha256(f.read_bytes()).hexdigest()
                            for f in [Path(__file__).resolve(), ROOT / "adapters/hook_runner.py",
                                      *sorted((ROOT / "core").glob("*.py"))]})
    path = folder / "manifest.json"
    if path.exists() and json.loads(path.read_text(encoding="utf8")) != manifest:
        p.error("配置或代码变化，请使用新批次")
    save(path, manifest)
    client = LiveClients()
    if not a.full and a.budget >= n * 4 and not list(folder.glob("*/*/001.json")):
        from concurrent.futures import ThreadPoolExecutor

        def prepare(item):
            name, task = item
            arms = list(ARMS)
            secrets.SystemRandom().shuffle(arms)
            for arm in arms:
                users = task["users"]
                limit = len(users) * (2 if arm == "guard" else 1)
                calls = Calls(client, folder / name / arm, limit)
                run_arm(users, arm, calls, task.get("pivot"))

        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(prepare, data.items()))
        run(data, client, folder, 0)
    else:
        run(data, client, folder, a.budget)


if __name__ == "__main__":
    main()
