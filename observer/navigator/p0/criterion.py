"""Classify the role of the local criterion separately from the amount of work."""

from __future__ import annotations
import re
from .contract import position
from .criterion_reading import extract
from .course import interpret, _hold
from .progress import ProgressLane, ProgressService, CHANGE


def _exact_review(q, a, observed):
    """Do not infer a reference from a substring, similarity or later text.
    Current reviews need a separately cited exact user excerpt. An earlier
    utterance must also have been registered as the same choice at that time.
    All other missing references stay unresolved.
    """
    raw = a["review"]
    if not raw.strip() or re.fullmatch(r"[0-9]+[ua][0-9]*", raw):
        return a
    matches = [r for r in q.lines if r["text"] == raw]
    if len(matches) != 1:
        return a
    r = matches[0]
    if r["role"] != "user" or r["id"] not in a["refs"]:
        return a
    at = position(r["id"])
    if at == q.turn:
        if (
            a["step"] != "review"
            or r["id"] != a["cite"]
            or not a["excerpt"].strip()
            or raw == a["excerpt"]
            or a["excerpt"] not in raw
        ):
            return a
    elif not any(
        d["turn"] == at
        and d["anchor"] == a["goal"]
        and d["review"] == r["id"]
        and d["action"] == "closed"
        and d.get("basis") in ("reviewed", "chosen")
        for d in observed
    ):
        return a
    return dict(a, review=r["id"])


def decide(q, reply, previous=(), observed=(), *, exact=True):
    return resolve_criterion(q, extract(q, reply), previous, observed, exact=exact)


def resolve_criterion(q, orig, previous, observed, *, exact=True):
    a = _exact_review(q, orig, observed) if exact else orig
    role = a["effect"]
    # A real change of planned scope can create a new tradeoff now even if
    # there were no repeated refinements to the smaller idea beforehand.
    d = interpret(q, a, previous, observed, scope_change=role == "independent")
    d["effect"] = role
    if a is not orig:
        d["reviewSource"] = (
            "exact_current_user_quote"
            if position(a["review"]) == q.turn
            else "exact_confirmed_user_quote"
        )
    if role == "unknown" and d["action"] not in ("out_of_scope", "closed"):
        d.update(action="unknown", result="unknown", note="", basis="uncertain")
    elif role == "supports" and d["action"] not in (
        "unknown",
        "out_of_scope",
        "closed",
    ):
        # A subtest may sound specific, but it need not have displaced the aim.
        if d["step"] in CHANGE:
            _hold(d, "test_or_replacement")
        else:
            d.update(action="quiet", result="using", basis="original_test", note="")
    elif d["action"] == "offer":
        if d["step"] in CHANGE and role != "condition":
            _hold(d, "unsettled_consequence")
        elif d["result"] == "focus" and role != "independent":
            _hold(d, "unsettled_criterion")
    return d


class StrictLane(ProgressLane):
    def _handoff_record(self, q, reply):
        return decide(q, reply, self.outbox, self.readings, exact=False)


class CriterionLane(ProgressLane):
    def _handoff_record(self, q, reply):
        return decide(q, reply, self.outbox, self.readings)


class CriterionService(ProgressService):
    live_engine = CriterionLane
