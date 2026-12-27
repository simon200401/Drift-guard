import json
import os
import sys
from pathlib import Path
from unittest.mock import patch
from collections import Counter

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from core.v2 import sources
from core.v2.schemas import Session, Revision, Turn
from core.v2.prompts import context, encode


def run():
    counts = Counter()
    problems = []
    for tag in ("dynamic_030", "validation_030", "value_031"):
        d = json.load(open(Path(__file__).resolve().parents[1] / tag / "results.json"))
        traces = (
            {k: x["guard"] for k, x in d["traces"].items()}
            if "traces" in d
            else {k: v for k, v in d["live"].items() if k.endswith("guard")}
        )
        for k, trace in traces.items():
            counts["traces"] += 1
            s = Session(schema_version=2, session_id="synthetic")
            rows = {r["audit"]["turn"]: r for r in trace["rows"]}
            for i in range(1, max(rows) + 1):
                if i not in rows:
                    counts["decision_gap"] += 1
                    s.turns.append(
                        Turn(turn=i, user="", assistant="", queued=0, status="decision")
                    )
                    continue
                r = rows[i]
                a = r["audit"]
                counts["rows"] += 1
                t = Turn(
                    turn=i,
                    user=r.get("wire", r["user"]),
                    assistant=r["answer"],
                    queued=0,
                    status="current" if not a["error"] else "failed",
                )
                s.turns.append(t)
                s.revisions = [
                    Revision.model_validate(v)
                    for v in trace["revisions"]
                    if v["written_turn"] < i
                ]
                if any(u.source_turn not in rows for u in s.active().values()):
                    counts["skip_missing_source"] += 1
                    continue
                old = s.model_dump_json()
                with patch.dict(os.environ, {sources.FLAG: "0"}):
                    before = context(s, t)
                with patch.dict(os.environ, {sources.FLAG: "1"}):
                    try:
                        after = context(s, t)
                    except ValueError as e:
                        problems.append((tag, k, i, str(e)))
                        counts["failed"] += 1
                        continue
                assert old == s.model_dump_json()
                assert set(before["memory"]) == set(after["memory"])
                for name, item in after["memory"].items():
                    u = s.active()[name]
                    assert (
                        item["version"] == u.version
                        and item["source_turn"] == u.source_turn
                    )
                    if item["kind"] == "stance":
                        assert (
                            item["authority"] == "assessment"
                            and item["evidence"] == u.evidence
                        )
                        continue
                    assert item["authority"] == "user_text"
                    assert item["value"] in sources.plain(
                        s.turns[u.source_turn - 1].user
                    )
                    counts["user_items"] += 1
                    if "assistant_options" in item:
                        counts["choice_context"] += 1
                counts["checked"] += 1
                counts["new_history_loss"] += len(after["history"]) < len(
                    before["history"]
                )
                counts["new_reply_loss"] += len(after["assistant"]) < len(
                    before["assistant"]
                )
                counts["baseline_chars"] += len(encode(before))
                counts["source_chars"] += len(encode(after))
    return dict(counts=counts, problems=problems)


if __name__ == "__main__":
    result = run()
    print(json.dumps(result, ensure_ascii=False))
    assert not result["problems"]
    assert result["counts"] == dict(
        traces=37,
        rows=419,
        checked=364,
        decision_gap=16,
        skip_missing_source=55,
        user_items=1594,
        new_history_loss=0,
        new_reply_loss=0,
        baseline_chars=1573468,
        source_chars=1810141,
    )
