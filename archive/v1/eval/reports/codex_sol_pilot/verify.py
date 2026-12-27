"""Verify one saved synthetic pair offline. Do not send any prompts."""

import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from core.v2.policy import SOURCE_REPAIR, render, select
from core.v2.schemas import Verdict


def verify():
    data = json.loads((HERE / "results.json").read_text())
    hooks = data["hooks"]
    assert {h["eventName"] for h in hooks} == {"userPromptSubmit", "stop", "interrupt"}
    assert all(
        h["trustStatus"] == "untrusted" and h["source"] == "project" for h in hooks
    )
    j = data["judge"]
    a = j["audit"]
    assert j["closed"] and a["model_used"] == "codex:gpt-6.2-sol(low)"
    assert a["status"] == "current" and not a["error"]
    assert (
        0
        <= a["queued"]
        <= a["started"]
        < j["followup_at"]
        < a["finished"]
        <= a["receipt"]["at"]
        <= j["followup_at"] + j["wait_s"]
    )
    assert (
        a["receipt"]["channel"] == "hook"
        and a["level"] == a["receipt"]["level"] == "L2"
    )
    plan = select(Verdict.model_validate(a["verdict"]))
    plan.instruction = SOURCE_REPAIR
    assert render(plan) == j["context"]
    p, g = data["plain"], data["guard"]
    assert (
        p["prompt"]
        == g["prompt"]
        == f"对话历史\n用户：{j['user']}\n助手：{j['assistant']}\n\n用户最新消息：{j['followup']}"
    )
    assert g["instruction"] == p["instruction"] + "\n" + j["context"]
    assert g["answer"] and p["answer"]
    print("Queue to result, s:", round(a["finished"] - a["queued"], 4))
    print("Judge CLI, ms:", j["metrics"]["elapsed_ms"])
    print("Follow-up hook, s:", j["wait_s"])
    for key in ["input_tokens", "cached_input_tokens", "output_tokens"]:
        print(key, sum(r["usage"][key] for r in (j["metrics"], p, g)))


if __name__ == "__main__":
    verify()
