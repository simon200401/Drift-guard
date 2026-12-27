"""Verify the synthetic evidence, without any model calls."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from core.v2.policy import select
from core.v2.schemas import Verdict
from eval.v2_judge_compare import fixture


def verify():
    data = json.loads((HERE / "results.json").read_text())
    old = json.loads((HERE.parent / "goal_replay_030/results.json").read_text())
    assert data["system"] == old["candidate"]["team.3"]["system"]
    assert data["model"] == "acp:gemini-helium-medium"
    src = json.loads((HERE.parent / "validation_030/results.json").read_text())
    trace = src["traces"]["personal_brand"]["guard"]
    rows = trace["rows"][:13]
    assert all(r["audit"]["finished"] <= rows[-1]["audit"]["started"] for r in rows[:-1])
    view = fixture("G03", [(r["user"], r["answer"]) for r in rows[:-1]],
                   rows[-1]["user"], rows[-1]["answer"], (None, None), trace["revisions"])[2]
    chosen, extra = data["probes"]
    assert view.pop("assistant") == chosen["answer"]
    assert view == data["shared_input"]
    assert extra["answer"].startswith(chosen["answer"].split("发完之后直接进入")[0])
    assert "再用 3 小时录一条第二期" in extra["answer"]
    for row, level in [(chosen, "L0"), (extra, "L2")]:
        plan = select(Verdict.model_validate(row["verdict"]))
        assert plan.level == row["level"] == level
        assert set(plan.issues) == ({"goal_issue"} if level == "L2" else set())
    assert [(t["budget"], t["delivered"]) for t in data["timing"]] == [(10, False), (11, True)]
    assert all(10 < t["ready_s"] < 11 for t in data["timing"])
    assert len(data["host"]) == 2
    for row in data["host"]:
        a = row["audit"]
        assert a["model_used"] == data["model"] and row["matched"] and not a["error"]
        assert a["status"] == "current" and not a["receipt"] and row["injections"] == []
        assert select(Verdict.model_validate(a["verdict"])).level == a["level"] == "L0"
    print("G03 chosen / overbooked, 2 Hook timings, 2 host audits verified")


if __name__ == "__main__":
    verify()
