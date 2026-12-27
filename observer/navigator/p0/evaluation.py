"""Small, evidence-first measures. No composite score or synthetic user claims."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Opportunity:
    key: str
    earliest: int
    latest: int
    category: str
    judgement: str = "yes"  # yes | no | disputed | unknown

    def __post_init__(self):
        if (
            not self.key
            or self.earliest < 1
            or self.latest < self.earliest
            or self.judgement not in ("yes", "no", "disputed", "unknown")
        ):
            raise ValueError("无效的评价时段")


@dataclass(frozen=True)
class Rating:
    notice: str
    opportunity: Optional[str]
    judgement: str  # reasonable | wrong | disputed | unknown
    detail: str = ""

    def __post_init__(self):
        if not self.notice or self.judgement not in (
            "reasonable",
            "wrong",
            "disputed",
            "unknown",
        ):
            raise ValueError("无效的评语")


def ratio(n, d):
    return {"numerator": n, "denominator": d, "ratio": n / d if d else None}


def evaluate(outbox, opportunities=(), ratings=(), *, notes=()):
    desired = {o.key: o for o in opportunities}
    reviewed = {r.notice: r for r in ratings}
    if len(desired) != len(opportunities) or len(reviewed) != len(ratings):
        raise ValueError("变化或评语编号重复")
    signals = {s["id"]: s for s in outbox}
    if len(signals) != len(outbox) or not set(reviewed) <= set(signals):
        raise ValueError("提醒标识错误")
    if any(r.opportunity and r.opportunity not in desired for r in ratings):
        raise ValueError("评语缺少对应的重要变化")
    # Transport success is not necessarily visible. Count only actual display
    # receipts. A benchmark sink can never manufacture human feedback.
    shown = [s for s in outbox if s["status"] == "shown" and s["shown"] is not None]
    definitive = []
    covered = set()
    disputed = []
    unrated = []
    missed_timing = []
    for item in shown:
        mark = reviewed.get(item["id"])
        if not mark or mark.judgement == "unknown":
            unrated.append(item["id"])
            continue
        if mark.judgement == "disputed":
            disputed.append(item["id"])
            continue
        definitive.append(mark)
        if mark.judgement == "reasonable" and mark.opportunity:
            period = desired[mark.opportunity]
            # A point may be semantically reasonable but arrive after its opportunity.
            if period.category != item["category"]:
                raise ValueError("变化与评语不匹配")
            sent_turn = item.get("shownTurn", item["turn"])
            if not period.earliest <= sent_turn <= period.latest:
                missed_timing.append(item["id"])
            elif period.judgement == "yes":
                covered.add(period.key)
    considered = {o.key for o in opportunities if o.judgement == "yes"}
    feedback = [s["feedback"] for s in shown if s["feedback"]]
    return dict(
        visible=len(shown),
        reviewedAccuracy=ratio(
            sum(x.judgement == "reasonable" for x in definitive), len(definitive)
        ),
        opportunitiesCovered=ratio(len(covered), len(considered)),
        interruptionAmongResponses=ratio(
            sum("interrupt" in f for f in feedback), len(feedback)
        ),
        deliveryWithoutRating=unrated,
        disputedDeliveries=disputed,
        unconfirmedOpportunities=[
            o.key for o in opportunities if o.judgement in ("disputed", "unknown")
        ],
        missedOpportunities=sorted(considered - covered),
        missedTiming=missed_timing,
        feedbackUnknown=len(shown) - len(feedback),
        helpAndInterruption=sum({"interrupt", "helpful"} <= set(f) for f in feedback),
        shadow=sum(s["status"] == "shadow" for s in outbox),
        simulated=sum(s["status"] == "simulated" for s in outbox),
        qualitative=list(notes),
    )
