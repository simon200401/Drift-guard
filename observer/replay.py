"""Offline release check and example runner. No network, model, or host required.

Readings are saved answers to content-bound model requests. The example replays
the actual decision and delivery code one completed exchange at a time.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from navigator.analysis import AnalysisError
from navigator.record import History, Message, Turn
from navigator.p0.numbered import view
from navigator.p0.transition import TransitionLane, current, trigger
from choices.consider import material
from choices.decision import ConsiderLane

ROOT = Path(__file__).resolve().parent
GROUPS = ("depth", "paired", "natural")
LANES = {"baseline": TransitionLane, "consider": ConsiderLane}
TITLES = {"baseline": "原型", "consider": "实验方案"}
STATUS = {
    "ready": "模拟提醒",
    "closed": "已处理",
    "quiet": "安静",
    "watch": "继续观察",
    "unknown": "依据不足",
    "duplicate": "不重复提醒",
    "out_of_scope": "讨论范围外",
}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(group, file):
    return json.loads((ROOT / "data" / group / file).read_text(encoding="utf-8"))


class Cursor:
    """Only reveal the turns that have already happened to the reader."""

    selected = "00000000-0000-4000-9000-000000000001"

    def __init__(self):
        self.turns = []
        self.closed = False

    def append(self, user, assistant):
        n = str(len(self.turns) + 1)
        self.turns.append(
            Turn(
                n,
                "completed",
                (
                    Message("u" + n, "user", user, "input"),
                    Message("a" + n, "assistant", assistant, "final_answer"),
                ),
            )
        )

    def poll(self):
        require(not self.closed, "closed example")
        return History(self.selected, None, tuple(self.turns))

    def stop(self):
        self.closed = True


def reading(q, bank, arm, engine):
    """A changed input must never silently reuse an unrelated answer."""
    slot = bank.get(q.digest, {})
    require(arm in slot, "No recording for this conversation prefix")
    value = deepcopy(slot[arm])
    require(
        value["inputKey"] == q.digest and value["level"] == q.level,
        "Input or model level changed",
    )
    require(
        value["observationKey"] == (material(q)[2] if arm == "consider" else q.digest),
        "Reading contract changed",
    )
    value["replayed"] = True
    if arm == "baseline":
        try:
            needed = trigger(
                current(q, value, engine.outbox, engine.readings), engine.readings
            )
        except AnalysisError:
            # The lane reports an invalid semantic reading as unknown.
            needed = False
        if needed:
            extra = deepcopy(slot.get("check"))
            require(
                extra
                and extra["inputKey"] == extra["observationKey"] == view(q).digest
                and extra["level"] == q.level,
                "Missing or stale second reading",
            )
            value["follow"] = dict(extra, replayed=True)
    return value


def run(lines, bank, arm, seen=None):
    reader = Cursor()
    lane = LANES[arm](reader, mode="display")
    result = []
    try:
        lane.sync()
        for n, (user, assistant) in enumerate(lines, 1):
            reader.append(user, assistant)
            job = lane.next_job()
            require(job is not None and job.request.turn == n, "No matching request")
            q = job.request
            require(
                [m["text"] for m in q.lines] == [s for pair in lines[:n] for s in pair],
                "Source mismatch",
            )
            value = reading(q, bank, arm, lane)
            if seen is not None:
                seen.add((q.digest, arm))
                if "follow" in value:
                    seen.add((q.digest, "check"))
            action = lane.finish(job, value)
            event = lane.readings[-1]
            notification = lane.dispatch(lambda _: "simulated")
            require(
                event["action"] == action and bool(notification) == (action == "ready"),
                "Delivery mismatch",
            )
            if notification:
                details = lane.reminder_detail(notification["id"])
                require(
                    details["note"] == notification["note"] == event["note"],
                    "Changed wording",
                )
                require(
                    all(row["turn"] <= n for row in details["lines"]), "Future evidence"
                )
            require(lane.dispatch(lambda _: "simulated") is None, "Duplicate delivery")
            require(
                set(event["refs"] + event.get("checkRefs", []))
                <= {m["id"] for m in q.lines},
                "Unbound reference",
            )
            result.append(
                {
                    key: event[key]
                    for key in (
                        "action",
                        "note",
                        "refs",
                        "why",
                        "checkRefs",
                        "checkWhy",
                    )
                    if key in event
                }
            )
    finally:
        lane.close()
    return result


def cases():
    for group in GROUPS:
        for name, case in read(group, "conversations.json").items():
            yield group, name, case


def verify():
    totals = Counter()
    for group in GROUPS:
        inputs = read(group, "conversations.json")
        bank = read(group, "readings.json")
        seen = set()
        # The row-level expectations and saved outcomes never enter the engine.
        got = {
            k: {arm: run(c["lines"], bank, arm, seen) for arm in LANES}
            for k, c in inputs.items()
        }
        ref = read(group, "reference.json")
        require(got == ref["outputs"], f"{group}: output, evidence or timing changed")
        require(set(got) == set(ref["expectations"]), f"{group}: incomplete metadata")
        require(
            seen == {(vid, arm) for vid, r in bank.items() for arm in r},
            f"{group}: unused readings",
        )
        totals.update(
            cases=len(got),
            turns=sum(len(c["lines"]) for c in inputs.values()),
            prefixes=len(bank),
            recordings=len(seen),
        )
    return dict(totals)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument(
        "--list", action="store_true", help="list the included synthetic conversations"
    )
    mode.add_argument(
        "--verify",
        action="store_true",
        help="check all recordings against the saved runs",
    )
    mode.add_argument(
        "--case", metavar="NAME", help="a name shown by --list (default: glass_batch)"
    )
    p.add_argument("--through", metavar="N", type=int, help="stop after exchange N")
    p.add_argument(
        "--compare",
        action="store_true",
        help="include the non-default research variant",
    )
    a = p.parse_args()
    if (a.list or a.verify) and (a.compare or a.through is not None):
        p.error("--through and --compare apply to a single conversation")
    if a.verify:
        print("Offline replay OK", verify())
        return
    if a.list:
        for group, name, case in cases():
            print(group, name, case["title"], len(case["lines"]))
        return
    found = next((t for t in cases() if t[1] == (a.case or "glass_batch")), None)
    if not found:
        p.error("Unknown example. Use --list.")
    group, name, case = found
    if a.through is not None and not 1 <= a.through <= len(case["lines"]):
        p.error("Turn out of range.")
    lines = case["lines"][: a.through]
    bank = read(group, "readings.json")
    result = {
        arm: run(lines, bank, arm) for arm in (LANES if a.compare else ["baseline"])
    }
    print(f"{name} · 合成对话 · 离线回放")
    for n, (user, assistant) in enumerate(lines, 1):
        print(f"\n{n:02d}　用户　{user}\n    AI　{assistant}")
        for arm, events in result.items():
            event = events[n - 1]
            print(f"    {TITLES[arm]} · {STATUS[event['action']]}　{event['note']}")
            if event["note"]:
                print(
                    "    依据　"
                    + " ".join(
                        dict.fromkeys(event["refs"] + event.get("checkRefs", []))
                    )
                )


if __name__ == "__main__":
    main()
