"""Offline timing sensitivity. No claim of delivered or effective interventions."""
from pathlib import Path
import json

def calculate(suite):
    data = json.loads((Path(__file__).resolve().parents[1] / suite / "results.json").read_text())
    delays = []
    issues = []
    for name, arms in data["traces"].items():
        rows = arms["guard"]["rows"]
        for row, nxt in zip(rows, rows[1:]):
            audit = row["audit"]
            delay = audit["finished"] - nxt["times_s"]["user_at"]
            delays.append(delay)
            if audit["raw_level"] in ("L1", "L2"):
                issues.append((name, row["n"], delay, bool(audit["receipt"])))
    print(suite, "pairs", len(delays), "flags", len(issues),
          "observed receipts", sum(x[-1] for x in issues))
    for budget in (10, 11, 12, 14):
        extra = [max(0, min(t, budget) - 10) for t in delays]
        print(budget, "within", sum(t <= budget for _, _, t, _ in issues),
              "extra seconds across pairs", round(sum(extra), 2),
              "additional flags", [(k, n) for k, n, t, _ in issues if 10 < t <= budget])

if __name__ == "__main__":
    for suite in ("dynamic_030", "validation_030"):
        calculate(suite)
