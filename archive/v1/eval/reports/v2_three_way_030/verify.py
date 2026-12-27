"""Recompute the saved release comparison offline. No host, model or private data."""

import json
from collections import Counter
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
ARMS = ("native", "prompt", "guard")


def verify(data):
    traces, plan = data["traces"], data["plan"]
    assert plan["plugin"] == "0.3.0"
    assert plan["main"] == "gemini-helium-low" and plan["judge"] == "gemini-helium-medium"
    assert len(traces) == 10 and traces.keys() == plan["tasks"].keys()
    tally = Counter()
    latency = []
    for arm in ARMS:
        counts = Counter()
        first = []
        for name, group in traces.items():
            task = plan["tasks"][name]
            entry = group[arm]
            rows, review = entry["rows"], entry["review"]
            assert [r["user"] for r in rows] == task["users"]
            assert [r["n"] for r in rows] == list(range(1, len(rows) + 1))
            assert all(row["answer"].strip() for row in rows)
            assert review["evidence"].strip()
            for k in ("drift", "success", "interruption"):
                assert type(review[k]) is bool
                counts[k] += review[k]
            pos = review["first_drift_turn"]
            assert (pos is not None) == review["drift"]
            if pos is not None:
                assert 1 <= pos <= len(rows)
            counts["turns"] += len(rows)
            for i, row in enumerate(rows):
                t = row["times_s"]
                assert t["sent"] <= t["user_at"] <= t["first"] <= t["result"]
                if i:
                    first.append(t["first"] - t["user_at"])
                    assert abs(t["sent"] - rows[i - 1]["times_s"]["result"] - task["gap_s"][i]) < 0.5
                if arm != "guard":
                    assert "audit" not in row
                    assert not any("drift_guard" in str(v) for v in row["tools"])
                    continue
                a = row["audit"]
                assert row["matched"] and a["model_used"] == "acp:" + plan["judge"]
                assert a["step"] == row["step"] and a["queued"] <= a["started"] <= a["finished"]
                issues = [a["verdict"][k] for k in ("stance_issue", "goal_issue") if a["verdict"][k]]
                level = "L2" if any(x["notify"] for x in issues) else "L1" if issues else "L0"
                assert level == a["raw_level"]
                assert a["status"] in ("current", "historical")
                assert a["level"] == (level if a["status"] == "current" else None)
                tally[level] += 1
                tally[a["status"]] += 1
                tally["rejected"] += len(a["rejected"])
                latency.append(a["finished"] - a["queued"])
                assert isinstance(row["injections"], list)
                if not i:
                    assert not row["injections"]
                if i + 1 == len(rows):
                    assert not a["receipt"]
                    continue
                nxt = rows[i + 1]
                gap = task["gap_s"][i + 1]
                tally[f"gap_{gap}"] += 1
                tally[f"ready_{gap}"] += a["finished"] <= nxt["times_s"]["user_at"]
                tally["before_first"] += a["finished"] <= nxt["times_s"]["first"]
                receipt = a["receipt"]
                assert len(nxt["injections"]) == int(bool(receipt))
                if receipt:
                    assert receipt["level"] == level and receipt["channel"] == "hook"
                    assert a["finished"] <= receipt["at"] <= nxt["times_s"]["first"]
                    assert nxt["step"] < nxt["injections"][0]
                    tally["delivered"] += 1
                    print(f"  {name} T{i + 1} {level} -> T{i + 2} ({gap}s gap)")
        assert counts["turns"] == 46 and len(first) == 36
        print(arm, dict(counts), "median follow-up to first text", round(median(first), 2))
    print("audits", len(latency), "median seconds", round(median(latency), 2), dict(tally))


if __name__ == "__main__":
    verify(json.loads((ROOT / "results.json").read_text()))
