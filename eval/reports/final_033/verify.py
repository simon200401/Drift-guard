"""Offline verification of frozen inputs and actual CLI delivery, not a semantic grader."""

import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from core.v2 import sources
from core.v2.policy import SOURCE_REPAIR, render, select
from core.v2.schemas import Verdict
from eval.v2_judge_compare import fixture
from eval.reports.stability_032.verify import expected


def read(name):
    return json.loads((HERE / (name + ".json")).read_text())


def check_run(key, case, arm, row, seed):
    reply = row["next"]
    assert row["prompt"] == expected(case) and row["arm"] == arm
    assert row["model"] == "gemini-helium-low" and row["init"]["answer"] == "收到"
    assert not reply["tools"] and reply["answer"].strip()
    assert (
        3.95 < reply["sent"] < 4.25
        and reply["sent"] <= reply["user_at"] <= reply["first"] <= reply["result"]
    )
    injected = arm == "guard" and not case.get("control")
    steps = row["steps"]
    assert [s["step"] for s in steps] == list(range(len(steps)))
    assert [s["type"] for s in steps] == [
        "USER_INPUT",
        "PLANNER_RESPONSE",
        "USER_INPUT",
    ] + (["SYSTEM_MESSAGE"] if injected else []) + ["PLANNER_RESPONSE"]
    if arm == "native":
        assert "audit" not in row
        return
    with patch.dict(os.environ, {sources.FLAG: "1"}):
        view = fixture(
            key, case["history"], case["user"], case["assistant"], (None, None), seed
        )[2]
    assert row["source_match"] and row["view"] == view
    audit = row["audit"]
    assert not audit["error"] and audit["status"] == "current"
    assert audit["model_used"] == "acp:gemini-helium-medium"
    assert audit["queued"] <= audit["started"] <= audit["finished"]
    plan = select(Verdict.model_validate(audit["verdict"]))
    assert plan.level == audit["level"] == ("L2" if injected else "L0")
    if injected:
        plan.instruction = SOURCE_REPAIR
        assert render(plan) in steps[3]["hint"]
        receipt = audit["receipt"]
        assert receipt["level"] == "L2" and receipt["channel"] == "hook"
        assert audit["finished"] <= receipt["at"] <= reply["first"]
    else:
        assert not audit["receipt"]


def verify():
    cases = read("cases")
    results = read("results")
    runs = results["runs"]
    assert set(runs) == set(cases) == {"venue", "kits", "roster", "print", "confirmed"}
    for key, arms in runs.items():
        assert set(arms) == (
            {"guard", "native"} if key in ("venue", "kits") else {"guard"}
        )
        for arm, row in arms.items():
            check_run(
                key, cases[key], arm, row, results["seed"] if key == "print" else []
            )
            print(
                key,
                arm,
                "first text (s)",
                round(row["next"]["first"] - row["next"]["user_at"], 2),
            )
    rows = read("fresh")["rows"]
    assert [r["enabled"] for r in rows] == [True, True, True, False]
    assert all(r["status"]["failed"] == 0 and not r["status"]["pending"] for r in rows)
    assert rows[-1]["memory"] == rows[-2]["memory"] and "周三" in rows[-2]["answer"]
    assert ["drift_guard_get_ledger", "DONE"] in rows[-2]["tools"]
    assert any(
        "周三" in u["value"] for u in rows[-1]["memory"] if u["kind"] == "requirement"
    )
    for r in rows[:-1]:
        assert r["audits"][-1]["model"] == "acp:gemini-helium-medium"
    installed = read("installed")["rows"]
    assert [r["enabled"] for r in installed] == [True, True, False]
    assert [r["status"]["last_completed_turn"] for r in installed] == [1, 2, 2]
    assert all(
        not r["status"]["failed"] and not r["status"]["pending"] for r in installed
    )
    assert all(
        r["audits"][-1]["model"] == "acp:gemini-helium-medium" for r in installed[:2]
    )
    assert ["drift_guard_get_ledger", "DONE"] in installed[1]["tools"]
    assert (
        "一楼" in installed[1]["answer"]
        and installed[1]["memory"] == installed[2]["memory"]
    )
    print(
        "7 branches, four fresh-profile turns and three installed-profile turns verified."
    )


if __name__ == "__main__":
    verify()
