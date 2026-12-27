"""Qualify only a notice that rests on a first experiment or a putative agenda switch.

A focused observer can veto or hold a subsequent alert; it cannot issue one.
Neither the first opinion nor user-facing delivery state goes to that reader.
The choice to check is made by a deterministic function of observed evidence.
"""

from __future__ import annotations
from ..analysis import AnalysisError
from .contract import position
from .revisit import current, ReturnLane
from .numbered import decide as second_decision


def trigger(record, observed):
    if record["action"] != "offer":
        return ""
    if record["result"] == "question":
        return "agenda"
    if record["result"] != "focus" or not record["earlier"]:
        return ""
    at = position(record["earlier"])
    prior = next((x for x in reversed(observed) if x["turn"] == at), None)
    if not prior or prior.get("kind") == "first":
        return "first"
    return ""


def held(d, reason, *, fresh=False):
    record = dict(d, action="watch", note="", resolution=reason)
    # The earlier reading remains auditable. A mere idea or drawing the
    # first usable version cannot later serve as affirmative evidence of
    # multiple rounds of refinement.
    if fresh:
        record.update(kind="first", result="plain")
    return record


def check(q, d, proof, observed):
    why = trigger(d, observed)
    if not why:
        return d
    if proof is None:
        raise AnalysisError("缺少与同一前文绑定的核对")
    aux = second_decision(q, proof)
    e = dict(
        d,
        checkKind=why,
        checkStep=aux["step"],
        checkScope=aux["scope"],
        checkRefs=aux["refs"],
        checkWhy=aux["why"],
        checkResult=aux["action"],
    )
    if aux["action"] == "unknown":
        raise AnalysisError("尚不能核实这次变化")
    if d["anchor"] != aux["anchor"] and (
        aux["anchor"] not in d["refs"] or d["anchor"] not in aux["refs"]
    ):
        return held(e, "different_question")
    if aux["scope"] in ("optional", "chosen", "covered") or aux["step"] in (
        "suggest",
        "make",
        "other",
        "review",
        "use",
        "execution",
    ):
        return held(
            e,
            "no_added_choice",
            fresh=aux["step"] in ("suggest", "make", "other", "use"),
        )
    if why == "agenda":
        if aux["effect"] == "condition" and aux["action"] == "offer":
            return dict(e, resolution="agenda_in_force")
        return held(e, "agenda_not_established", fresh=True)
    if aux["effect"] != "independent":
        return held(e, "role_not_established", fresh=True)
    if aux["step"] == "expand" and aux["action"] == "offer":
        return dict(e, resolution="wider_commitment")
    if aux["step"] != "polish":
        return held(e, "not_a_new_round")
    if aux["action"] == "offer" and aux["earlier"]:
        # Two readings can date the relevant local effort differently.
        # Accept a demonstrated earlier turn only if the contemporaneous
        # reading on this same issue confirms substantive local work.
        earlier = next(
            (x for x in reversed(observed) if x["turn"] == position(aux["earlier"])),
            None,
        )
        if (
            earlier
            and earlier["anchor"] == d["anchor"]
            and earlier["kind"] == "local"
            and earlier["action"] == "watch"
            and earlier["result"] in ("watch", "focus")
            and (not d["review"] or position(d["review"]) < earlier["turn"])
        ):
            return dict(e, resolution="corroborated_local_step")
    return held(e, "local_attempt", fresh=aux.get("before") == "idea")


def reduce(q, v, outbox=(), observed=()):
    d = current(q, v, outbox, observed)
    return check(q, d, v.get("follow"), observed)


class TransitionLane(ReturnLane):
    def _handoff_record(self, q, reply):
        return reduce(q, reply, self.outbox, self.readings)


def anticipate(observed, outbox):
    """A possible first-attempt comparison, never permission to send.

    Do not read ahead for a different active issue, a user review, a
    delivered episode or an earlier determination that was not a watch.
    The trigger at completion is checked again against new evidence.
    """
    if not observed:
        return False
    root = observed[-1].get("anchor")
    if not root:
        return False
    last = max(
        (
            r["turn"]
            for r in outbox
            if r["anchor"] == root and r["status"] not in ("failed", "revoked")
        ),
        default=0,
    )
    reset = 0
    waiting = False
    for r in observed:
        if r.get("anchor") != root:
            continue
        rev = r.get("review", "")
        if (
            rev
            and position(rev) == r["turn"]
            and (
                r.get("action") == "closed"
                or (r.get("result") == "using" and r.get("kind") == "using")
            )
        ):
            reset = r["turn"]
            waiting = False
        if (
            r["action"] == "watch"
            and r.get("kind") == "first"
            and r["result"] == "watch"
        ):
            waiting = True
    return waiting and (not last or last < reset)
