"""A real user review can coincide with continued work.

The raw judgement is unchanged. A same-matter earlier review is a separate
fact from what the user should have seen then. The underlying notification
still has to pass the existing version, source, scope and delivery checks.
"""

from __future__ import annotations
from ..analysis import AnalysisError
from .contract import position
from .relation import judge
from .progress import ProgressLane


def returned(row):
    """Only an on-record, same-turn review by the user, grounded in both sides."""
    n = row["turn"]
    own = row["review"]
    return bool(
        row.get("anchor")
        and own
        and position(own) == n
        and row["action"] == "quiet"
        and row["result"] == "using"
        and row.get("kind") == "using"
        and position(row["anchor"]) < n
        and {row["anchor"], own, str(n) + "a"}.issubset(row["refs"])
    )


def current(q, value, outbox=(), observed=()):
    # The view is local to duplicate resolution. Do not mutate the original
    # reading, the earlier UI state or the set of valid user decisions.
    if not isinstance(value, dict) or value.get("level") != q.level:
        raise AnalysisError("观察层级不同")
    d = judge(q, value, outbox, observed)
    if d["action"] != "duplicate" or d["result"] != "focus" or not d["review"]:
        return d
    via = [
        r
        for r in observed
        if r["anchor"] == d["anchor"] and r["review"] == d["review"] and returned(r)
    ]
    if not via:
        return d
    seen = [
        dict(r, action="closed") if returned(r) and r in via else r for r in observed
    ]
    new = judge(q, value, outbox, seen)
    if new["action"] == "offer":
        new["reentered"] = d["review"]
    return new


class ReturnLane(ProgressLane):
    def _handoff_record(self, q, reply):
        return current(q, reply, self.outbox, self.readings)
