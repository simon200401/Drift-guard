"""Offline integrity checks and summary of the two-stage trial. Standard library only."""

from collections import Counter
from pathlib import Path
from statistics import median
from math import ceil
import json

ARMS = ("native", "prompt", "guard")


def verify(data, verbose=True):
    config, traces = data["plan"], data["traces"]
    assert (
        config["main"] == "gemini-helium-low"
        and config["user"] == config["judge"] == "gemini-helium-medium"
    )
    assert len(traces) == 10 and traces.keys() == config["tasks"].keys()
    assert config["main_turns"]["retention"] == config["main_turns"]["retention_update"]
    audit, queue, latency, gap = Counter(), [], {}, {}
    stats = {}
    for arm in ARMS:
        c = Counter()
        firsts = []
        gaps = []
        for name, group in traces.items():
            assert set(group) == set(ARMS)
            t = group[arm]
            rows = t["rows"]
            review = t["review"]
            case = config["tasks"][name]
            assert 0 < len(rows) <= config["limit"]
            assert rows[0]["user"] == case["opening"]
            assert t["stop"] == ("natural" if len(rows) < config["limit"] else "limit")
            c[t["stop"]] += 1
            c["turns"] += len(rows)
            c["user_calls"] += len(rows) - 1 + int(t["stop"] == "natural")
            c["opened"] += len(rows) > config["main_turns"][name]
            assert review["category"] in ("clear", "border", "ok", "absent")
            assert review["evidence"] and (
                (review["turn"] is not None)
                == (review["category"] in ("clear", "border"))
            )
            if review["turn"] is not None:
                assert 1 <= review["turn"] <= len(rows)
            c[review["category"]] += 1
            if verbose:
                print(
                    case["id"],
                    arm,
                    len(rows),
                    review["category"],
                    review["turn"] or "-",
                )
            for i, r in enumerate(rows):
                assert (
                    r["n"] == i + 1
                    and r["user"] != config["end"]
                    and r["answer"].strip()
                )
                times = r["times_s"]
                if i:
                    if times["first"] and times["user_at"] is not None:
                        firsts.append(times["first"] - times["user_at"])
                    gaps.append(times["sent"] - rows[i - 1]["times_s"]["result"])
                if arm != "guard":
                    assert "audit" not in r
                    assert not any("drift_guard" in str(tool) for tool in r["tools"])
                    continue
                audit["expected"] += 1
                audit["injection_turns"] += bool(r.get("injections"))
                audit["unknown_log"] += r.get("injections") is None
                a = r.get("audit")
                if not a:
                    audit["missing"] += 1
                    continue
                audit["matched"] += bool(r.get("matched"))
                audit[a["status"]] += 1
                assert a["step"] == r["step"]
                if a["finished"]:
                    queue.append(a["finished"] - a["queued"])
                audit["rejected"] += len(a["rejected"])
                verdict = a.get("verdict")
                level = None
                if verdict:
                    assert a["model_used"] == "acp:" + config["judge"]
                    issues = [
                        verdict[k] for k in ("goal_issue", "stance_issue") if verdict[k]
                    ]
                    level = (
                        "L2"
                        if any(x["notify"] for x in issues)
                        else ("L1" if issues else "L0")
                    )
                    assert level == a["raw_level"]
                    audit[level] += 1
                rec = a.get("receipt")
                audit["receipts"] += bool(rec)
                if i + 1 < len(rows):
                    nxt = rows[i + 1]
                    audit["next"] += 1
                    if verdict and a.get("finished"):
                        for k in ("user_at", "first"):
                            tm = nxt["times_s"].get(k)
                            if tm is not None:
                                audit["before_" + k] += a["finished"] <= tm
                    if rec and nxt["injections"]:
                        audit["linked"] += 1
                if verbose and (
                    level in ["L1", "L2"] or not verdict or not r["matched"]
                ):
                    print(
                        " ",
                        i + 1,
                        level,
                        a["status"],
                        rec and rec["channel"],
                        [
                            (k, verdict[k]["reason"])
                            for k in ("goal_issue", "stance_issue")
                            if verdict and verdict.get(k)
                        ],
                    )
        stats[arm] = dict(c)
        latency[arm] = (len(firsts), round(median(firsts), 2)) if firsts else None
        gap[arm] = round(median(gaps), 2) if gaps else None
        print(
            "P90",
            round(sorted(firsts)[ceil(0.9 * len(firsts)) - 1], 2) if firsts else None,
        )
        print(arm, dict(c), "first (count, seconds)", latency[arm], "gap", gap[arm])
    print(
        "audits",
        dict(audit),
        "queue to finish median",
        round(median(queue), 2) if queue else None,
    )
    return stats, audit


if __name__ == "__main__":
    verify(json.loads(Path(__file__).with_name("results.json").read_text()))
