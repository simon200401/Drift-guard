"""An opt-in interpretation for the selected, complete visible discussion.

Preserve attribution. A quote and a cited turn are checked against original
messages. They do not by themselves prove the model's interpretation.
"""

from __future__ import annotations

from ..analysis import AnalysisError
from .contract import position
from .course_reading import extract
from .progress import ProgressLane, ProgressService, resolve


def _earlier_choice(rows, root):
    """Only an explicit scope covering the local pursuit can protect it.
    Do not give a passing reference, incidental preference or an assistant's
    own suggested review that power. A later same-matter review supersedes it.
    """
    for d in reversed(rows):
        if d.get("anchor") != root:
            continue
        if d.get("basis") == "reviewed" and d["review"]:
            return ""
        if (
            d.get("basis") == "chosen"
            and d["review"]
            and d.get("step") in ("polish", "expand")
        ):
            return d["review"]
    return ""


def _hold(d, basis):
    d.update(action="watch", result="watch", basis=basis, note="")


def decide(q, v, previous=(), observed=()):
    return interpret(q, extract(q, v), previous, observed)


def interpret(q, a, previous, observed, *, scope_change=False):
    who = a["cite"]
    line = next((m for m in q.lines if m["id"] == who), None)
    text = a["excerpt"].strip()
    if (
        line is None
        or position(who) != q.turn
        or who not in a["refs"]
        or not text
        or text not in line["text"]
    ):
        raise AnalysisError("本轮依据无法逐字核对")
    d = resolve(q, a, previous, observed, scope_change=scope_change)
    d.update(cite=who, excerpt=text)
    # Coverage in the assistant's words and a user revisiting the choice are
    # different events. Only the latter can rearm a delivered episode.
    if d["basis"] == "already_shown":
        d.update(action="quiet", result="using")
    if d["basis"] == "chosen" and not d["review"]:
        d.update(
            action="quiet",
            result="using" if d["step"] == "use" else "plain",
            basis="no_scope_reset",
        )
    if d["action"] == "offer":
        if d["result"] == "focus":
            prior = _earlier_choice(observed, d["anchor"])
            if prior and (not d["review"] or position(prior) > position(d["review"])):
                _hold(d, "recheck_scope")
        # An important new condition must be traceable to the actual assistant
        # commitment. A user's own plan is not evidence that AI imposed it.
        elif line["role"] != "assistant":
            _hold(d, "source_not_assistant")
    return d


class CourseLane(ProgressLane):
    def _handoff_record(self, q, reply):
        return decide(q, reply, self.outbox, self.readings)


class CourseService(ProgressService):
    live_engine = CourseLane
