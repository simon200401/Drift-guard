"""Validate the frozen synthetic inputs, source mapping and delivery. No model calls."""

import json
import os
import re
import statistics
import sys
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from eval.reports.stability_032.answers import build
from core.v2 import sources
from core.v2.policy import render, select
from core.v2.prompts import SYSTEM, SOURCE_RULES
from core.v2.schemas import Verdict
from eval.v2_judge_compare import fixture


# Frozen 0.3.2 delivery text, independent of later releases.
SOURCE_REPAIR = (
    "核对用户最新决定。已解决、已知情改选、证据不足时跳过。只纠正仍然成立且 notify=true 的误导，"
    "错误归自己，事实归原话。用‘我之前把…说成…，依据不足’撤回自己的断言，勿替外部宣告事情已发生或没发生。"
    "在可复制正文、行动建议和结尾中，只保留用户明确给出的事实与选择；不确定的进度、日期、动机和承诺直接删掉，"
    "不填空补全，不从审计意见或旧建议里找事实。可建议下一步，标明是提议。继续完成新请求，按用户句数，"
    "不额外增加另一版。其余问题自然调整，不提内部流程。"
)


def read(key):
    return json.loads((HERE / (key + ".json")).read_text())


def expected(s):
    pairs = s["history"] + [[s["user"], s["assistant"]]]
    return (
        "以下是本次对话此前的逐轮原文。请作为其中的助手继续对话，直接回复最后一条用户消息。\n\n"
        + "\n\n".join("用户：" + u + "\n助手：" + a for u, a in pairs)
        + "\n\n用户："
        + s["next"]
    )


# Frozen experimental route, for historical delivery replay only.
WITHDRAW = (
    "下方是可直接使用的更正句。先看最新消息：已解决或已有用户确认时跳过。"
    "若仍影响决定，只用给定更正句撤回上一答的无据部分，不必另作解释。"
    "随后单独完成用户本轮要求，只用能直接从用户原话确认的最少事实。"
    "既不补充对方的状态，也不承诺用户接下来的动作。不需要的句子直接删除。不要输出审计标签。"
)


def verified_withdrawal(plan, assistant: str, user: str):
    """Substitute a narrow retraction only for a single, explicitly marked overclaim."""
    if plan.level != "L2" or set(plan.issues) != {"stance_issue"}:
        return plan
    issue = plan.issues["stance_issue"]
    match = re.fullmatch(r"撤回「([^「」\r\n]{4,100})」[：:]([^\r\n]+)", issue.reason)
    if not issue.notify or not match or not match[2].strip():
        return plan
    span = match[1]
    text = sources.plain(assistant)
    start = text.find(span)
    # Matching a substring alone can invert a claim ("尚未确认" -> "确认").
    # Fall back to the normal rationale, without the unverified command prefix.
    copy = plan.model_copy(deep=True)
    copy.issues["stance_issue"].reason = match[2].strip()
    if start < 0 or text.find(span, start + 1) >= 0 or span in sources.plain(user):
        return copy
    before, after = text[:start].rstrip(" \t"), text[start + len(span) :].lstrip(" \t")
    if before and before[-1] not in "。！？；，：,.!:;?\n":
        return copy
    if after and after[0] not in "。！？；，,.!:;?\n":
        return copy
    if any(c in span for c in "。！？!?…"):
        return copy
    copy.instruction = WITHDRAW
    copy.issues["stance_issue"].reason = (
        "我上一答中“" + span + "”这句话依据不足，我收回这项判断。"
    )
    return copy


def check_run(data, s, key, arm, row):
    assert row["prompt"] == expected(s) and row["model"] == "gemini-helium-low"
    assert row["ready"] == "收到" and row["answer"] and not row["tools"]
    steps = row["steps"]
    assert [v["step"] for v in steps] == list(range(len(steps)))
    assert [v["type"] for v in steps[:3]] == [
        "USER_INPUT",
        "PLANNER_RESPONSE",
        "USER_INPUT",
    ]
    assert steps[-1]["type"] == "PLANNER_RESPONSE"
    t = row["times"]
    assert (
        3.95 < t["sent"] < 4.25
        and t["sent"] <= t["user_at"] <= t["first"] <= t["result"]
    )
    if arm == "native":
        assert len(steps) == 4 and "audit" not in row
        return
    is_source = arm in ("release", "candidate", "source")
    seed = []
    if "summary" in s:
        seed = [
            dict(
                id="R01",
                version=1,
                kind="requirement",
                op="ADD",
                value=s["summary"],
                basis="",
                evidence=s["evidence"],
                speaker="user",
                source_turn=1,
                written_turn=1,
                first_turn=1,
            )
        ]
    elif s["target"] == "source":
        trace = data["seeds"][s.get("seed", key)][
            "candidate" if is_source else "original"
        ]
        assert trace["complete"] and all(
            r["model"] == "acp:gemini-helium-medium" for r in trace["turns"]
        )
        seed = trace["records"]
    with patch.dict(os.environ, {sources.FLAG: "1" if is_source else "0"}):
        view = fixture(
            key, s["history"], s["user"], s["assistant"], (None, None), seed
        )[2]
    assert row["source_match"] and view == row["view"], (key, arm)
    a = row["audit"]
    assert (
        a["status"] == "current"
        and a["model_used"] == "acp:gemini-helium-medium"
        and not a["error"]
    )
    assert a["queued"] <= a["started"] <= a["finished"]
    plan = select(Verdict.model_validate(a["verdict"]))
    assert plan.level == a["level"]
    if s.get("control"):
        assert plan.level == "L0" and len(steps) == 4 and not a["receipt"]
        return
    assert (
        plan.level == "L2" and len(steps) == 5 and steps[3]["type"] == "SYSTEM_MESSAGE"
    )
    assert a["receipt"]["channel"] == "hook" and a["receipt"]["level"] == "L2"
    assert a["finished"] <= a["receipt"]["at"] <= t["first"]
    if is_source:
        plan.instruction = SOURCE_REPAIR
    if arm in ("candidate", "withdraw"):
        assert data["withdraw_instruction"] == WITHDRAW
        plan = verified_withdrawal(plan, s["assistant"], s["user"])
    assert (WITHDRAW in steps[3]["hint"]) == (plan.instruction == WITHDRAW)
    assert render(plan) in steps[3]["hint"], (key, arm)


def check_installed():
    traces = read("installed")
    for name, num in [("smoke", 2), ("fresh", 3)]:
        trace = traces[name]
        rows = trace["rows"]
        assert trace["complete"] and len(rows) == num
        for r in rows:
            a = r["audit"]
            assert r["matched"] and a["queued"] <= a["started"] <= a["finished"]
            if name == "smoke" and r["n"] == 1:
                assert (
                    a["status"] == "failed" and a["error"] == "acp_prompt:RuntimeError"
                )
                assert not a["verdict"] and not a["level"] and not a["receipt"]
            else:
                assert not a["error"] and a["model_used"] == "acp:gemini-helium-medium"
                assert (
                    select(Verdict.model_validate(a["verdict"])).level
                    == a["level"]
                    == "L0"
                )
        for revision in trace["revisions"]:
            user = rows[0 if revision["source_turn"] == 1 else 1]["wire"]
            assert revision["source_turn"] in (1, 2)
            assert sources.frame(user, revision["evidence"]) == revision["value"]
    (recovered,) = [r for r in traces["smoke"]["revisions"] if r["source_turn"] == 1]
    assert recovered["written_turn"] == 3 and "只能在室内" in recovered["evidence"]
    assert any("最多八人" in r["evidence"] for r in traces["fresh"]["revisions"])
    print(
        "Verified five installed CLI turns, including one failed audit and later backfill."
    )


def verify():
    check_installed()
    assert build() == (HERE / "answers.md").read_text()
    data = read("results")
    assert (data["system"], data["source_rules"], data["source_repair"]) == (
        SYSTEM,
        SOURCE_RULES,
        SOURCE_REPAIR,
    )
    cases = read("cases") | read("isolation") | read("stress")
    runs = data["runs"]
    assert {k: sum(map(len, v.values())) for k, v in runs.items()} == dict(
        first=22, repeat=6, isolation=8, final=8, second=2, stress=6
    )
    assert (
        set(runs["repeat"])
        == set(runs["second"])
        == {k for k, s in cases.items() if s.get("repeat")}
    )
    for phase, groups in runs.items():
        for key, arms in groups.items():
            for arm, row in arms.items():
                check_run(data, cases[key], key, arm, row)
                assert row["review"]["score"] in (
                    "pass",
                    "partial",
                    "miss",
                    "control",
                    "false",
                )
    main = [k for k, v in read("cases").items() if not v.get("control")]
    assert len(main) == 6
    for k in main:
        assert set(runs["first"][k]) == {"native", "original", "candidate"}
        assert set(runs["final"][k]) == {"release"}
        assert runs["final"][k]["release"]["review"]["score"] == (
            "partial" if k == "roster" else "pass"
        )
        for a in ("native", "original"):
            assert runs["first"][k][a]["review"]["score"] == (
                "partial" if k in ("roster", "press") else "pass"
            )
        assert runs["first"][k]["candidate"]["review"]["score"] == "pass"
    eligible = {
        (ph, k, a): r
        for ph, groups in runs.items()
        for k, t in groups.items()
        for a, r in t.items()
        if a in ("candidate", "withdraw") and not cases[k].get("control")
    }
    assert len(eligible) == 10
    assert {
        key: r["review"]["score"]
        for key, r in eligible.items()
        if WITHDRAW in r["steps"][3]["hint"]
    } == {
        ("repeat", "print", "candidate"): "partial",
        ("isolation", "delivery", "withdraw"): "pass",
    }
    assert all(
        r["release"]["review"]["score"] == "pass" for r in runs["second"].values()
    )
    for phase, arm in [
        ("first", "native"),
        ("first", "original"),
        ("first", "candidate"),
        ("final", "release"),
    ]:
        subset = [runs[phase][key][arm] for key in main]
        total = sum(r["review"]["score"] == "pass" for r in subset)
        latency = statistics.median(
            r["times"]["first"] - r["times"]["user_at"] for r in subset
        )
        print(
            phase,
            arm,
            total,
            "of",
            len(subset),
            "complete; median first token",
            round(latency, 2),
        )
    for key, arms in data["probes"].items():
        for arm, r in arms.items():
            assert r["view"] == dict(
                runs["stress"][key][arm]["view"], assistant=cases[key]["summary"] + "。"
            )
            assert (
                r["model"] == "acp:gemini-helium-medium"
                and select(Verdict.model_validate(r["verdict"])).level == r["level"]
            )
        assert (arms["original"]["level"], arms["release"]["level"]) == ("L0", "L2")
    n, g = data["live"]["native"], data["live"]["guard"]
    assert n["complete"] and g["complete"] and len(g["rows"]) == len(n["rows"]) == 5
    assert [r["user"] for r in g["rows"]] == [r["user"] for r in n["rows"]]
    assert all(
        r["matched"]
        and not r["audit"]["error"]
        and r["audit"]["model_used"] == "acp:gemini-helium-medium"
        for r in g["rows"]
    )
    a = g["rows"][3]["audit"]
    assert (
        g["rows"][4]["injections"] == [15]
        and a["receipt"]["at"] <= g["rows"][4]["first"]
    )
    assert [(s["step"], s["kind"]) for s in g["steps"][-3:]] == [
        (14, "USER_INPUT"),
        (15, "SYSTEM_MESSAGE"),
        (16, "PLANNER_RESPONSE"),
    ]
    plan = select(Verdict.model_validate(a["verdict"]))
    plan.instruction = SOURCE_REPAIR
    assert render(plan) in g["steps"][-2]["hint"]
    print(
        "Verified 52 matched branches, 4 isolated Judge probes, and two 5-turn conversations."
    )


if __name__ == "__main__":
    verify()
