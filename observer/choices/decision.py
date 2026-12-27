"""Practical choices and shared exploration within one discussion.

Keep two independent observations. Never use a general "the task is going
well" as evidence for a particular statement. Never infer a decision from a
short reply, a long silence, or the number of turns.
"""

from __future__ import annotations

from copy import deepcopy
import re

from navigator.analysis import AnalysisError, _shape
from navigator.observer import public_text
from navigator.p0.contract import position
from navigator.p0.policy import PLACEHOLDER
from navigator.p0.progress import ProgressLane
from navigator.p0.turnover import Ordered
from .model import material

POINTS = {"voice": "premature", "boundary": "premature", "criterion": "standard"}
COVERED = {"chosen", "explained", "corrected"}
TYPED_QUOTES = re.compile(r"[「“]([^」”]+)[」”]")
INSTRUCTION = re.compile(
    r"(?:你得先|请(?:先|再|你|确认)|需要你|你忘了|不妨先|记得先|最好先|你可能忘|提醒你|[\r\n])"
)


def require(condition, reason):
    if not condition:
        raise AnalysisError(reason)


def readable(text):
    return public_text(text).replace("；", "，").strip()


def content_warning(text, cited):
    if not text.strip() or len(text) > 80:
        return "length"
    if PLACEHOLDER.search(text) or INSTRUCTION.search(text):
        return "request"
    if text.count("「") != text.count("」") or text.count("“") != text.count("”"):
        return "quotation"
    evidence = [x.replace("**", "") for x in cited]
    for quote in TYPED_QUOTES.findall(text):
        if not any(quote in x for x in evidence):
            return "quotation"
    return ""


def validate(q, value, recipe=material):
    require(
        isinstance(value, dict)
        and value.get("inputKey") == q.digest
        and value.get("level") == q.level,
        "本次记录不属于当前原话。",
    )
    _, shape, signature = recipe(q)
    require(value.get("observationKey") == signature, "当前读法与返回不匹配。")
    a = value.get("analysis")
    _shape(a, shape)
    p, h = a["point"], a["path"]
    messages = {r["id"]: r for r in q.lines}
    require(a["why"].strip() and h["aim"] and a["refs"], "缺少可回看的依据。")
    # A reference may already be named elsewhere in the returned record.
    # Only follow explicit locations; never invent missing user assent.
    cited = list(
        dict.fromkeys(
            a["refs"]
            + [
                i
                for i in (
                    h["aim"],
                    h["prior"],
                    h["origin"],
                    h["review"],
                    p["person"],
                    p["from_id"],
                    p["origin"],
                )
                if i
            ]
        )
    )
    require(
        all(i in messages and position(i) <= q.turn for i in cited),
        "有一处依据无法定位。",
    )
    for k in (h["aim"], h["review"], p["person"]):
        require(not k or messages[k]["role"] == "user", "无法从本人原话核对这项选择。")
    require(
        {messages[i]["role"] for i in cited if position(i) == q.turn}
        == {"user", "assistant"},
        "本轮双方原话未齐。",
    )
    return a, cited, messages


def point_ok(q, p, rows):
    if not (
        p["person"]
        and p["origin"]
        and p["from_id"]
        and p["phrase"].strip()
        and p["basis"].strip()
    ):
        return False
    line = rows[p["from_id"]]
    return (
        line["role"] == "assistant"
        and position(p["from_id"]) == q.turn
        and p["phrase"].strip() in line["text"]
    )


def chain(h, turn, observed):
    """Earlier work is connected by a cited event, not the idea's title."""
    prior = h["prior"]
    at = position(prior) if prior else 0
    start = h["origin"]
    earlier = next((row for row in reversed(observed) if row["turn"] == at), None)
    valid = bool(0 < at < turn)
    ids = {position(start)} if start else set()
    if valid:
        ids.add(at)
        if earlier and earlier.get("step") in ("try", "polish", "expand"):
            ids.update(earlier.get("chain", ()))
    ids.add(turn)
    return sorted(ids), earlier if valid else None


def duplicate(row, observed, outbox):
    # A citation shared only through the global goal is insufficient.
    by_turn = {r["turn"]: r for r in observed}
    for item in reversed(outbox):
        if item["status"] in ("failed", "revoked"):
            continue
        prev = by_turn.get(item["turn"])
        if not prev or prev.get("topic") != row["topic"]:
            continue
        if row["topic"] == "point":
            same = row["point_start"] == prev.get("point_start") and row[
                "change"
            ] == prev.get("change")
        else:
            same = bool(set(row["chain"]) & set(prev.get("chain", ())))
        if not same:
            continue
        # Never reset just because a later reading called a prior reply a review.
        reset = row["review"]
        if reset and item["turn"] < position(reset) < row["turn"]:
            fact = by_turn.get(position(reset))
            if (
                fact
                and fact.get("review") == reset
                and fact.get("scope") in COVERED
                and (
                    fact["anchor"] == row["anchor"] or fact["anchor"] == prev["anchor"]
                )
            ):
                continue
        return True
    return False


def decide(q, value, outbox=(), observed=(), *, recipe=material):
    a, refs, lines = validate(q, value, recipe)
    p, h = a["point"], a["path"]
    why = readable(a["why"])
    n = q.turn
    message = a["message"]
    links, previous = chain(h, n, observed)
    reviewed = h["review"] if h["review"] != h["aim"] else ""
    result = dict(
        turn=n,
        anchor=h["aim"],
        refs=refs,
        review=reviewed,
        earlier=h["prior"],
        why=why,
        note="",
        chain=links,
        step=h["step"],
        scope=h["scope"],
        change=p["effect"],
        support=p["support"],
        topic=message,
        point_start=p["origin"],
        basis=readable(p["basis"]),
        activity=readable(h["detail"]),
        person=p["person"],
        role=a.get("role", ""),
        phrase=p["phrase"] if point_ok(q, p, lines) else "",
        kind="other",
    )

    def done(action, state, reason):
        return dict(result, action=action, result=state, resolution=reason)

    if message == "unknown":
        return done("unknown", "unknown", "insufficient")
    if h["step"] == "execution" and message not in ("point", "path"):
        return done("out_of_scope", "execution", "outside")
    if message not in ("point", "path"):
        if message == "hold":
            return done("watch", "watch", "waiting")
        if p["support"] == "corrected" or h["scope"] == "corrected":
            return done("closed", "closed", "clarified")
        if h["step"] == "testing":
            return done("quiet", "using", "serves_goal")
        if h["scope"] in COVERED:
            return done(
                "closed",
                "within" if h["scope"] == "chosen" else "closed",
                "scope_known",
            )
        return done("quiet", "plain", "ordinary")

    if message == "point":
        if p["support"] in COVERED:
            return done("closed", "closed", "point_known")
        if "role" in a and a["role"] not in ("on_behalf", "in_force"):
            return done("watch", "watch", "assistant_view")
        if p["effect"] not in POINTS or p["support"] != "open":
            return done("watch", "watch", "still_optional")
        if not point_ok(q, p, lines):
            return done("unknown", "unknown", "unverified_excerpt")
        result["kind"] = "binding"
        category = POINTS[p["effect"]]
    else:
        if h["scope"] in COVERED:
            return done("closed", "closed", "scope_known")
        if h["step"] not in ("expand", "polish") or h["scope"] != "open":
            return done("watch", "watch", "not_sustained")
        if not h["prior"] or position(h["prior"]) >= n or not h["origin"]:
            return done("watch", "watch", "no_prior")
        if (
            reviewed
            and position(h["prior"]) < position(reviewed)
            and h["step"] == "polish"
        ):
            return done("watch", "watch", "fresh_review")
        if h["step"] == "polish" and (
            not previous
            or previous.get("step") not in ("polish", "expand")
            or previous.get("scope") in COVERED
        ):
            return done("watch", "watch", "first_detail")
        result["kind"] = "local"
        category = "focus"
    if duplicate(result, observed, outbox):
        return done("duplicate", category, "already_presented")
    text = readable(a["note"])
    warning = content_warning(text, [lines[r]["text"] for r in refs])
    if warning:
        return done("watch", "watch", "wording_" + warning)
    result["note"] = text
    return done(
        "offer", category, "new_choice" if message == "point" else "new_investment"
    )


class ChoiceLane(ProgressLane):
    def _handoff_record(self, q, reply):
        return decide(q, reply, self.outbox, self.readings)

    def inspect(self, *, through=None, topic=None, raw=False):
        v = super().inspect(through=through, topic=topic, raw=raw)
        if through is not None:
            v["decisions"] = deepcopy(
                [x for x in v["decisions"] if x.get("knownAt", x["turn"]) <= through]
            )
        return v


class ChoiceService(Ordered):
    """One optional live reader and an independent retrospective timeline."""

    live_engine = ChoiceLane


class ConsiderLane(ChoiceLane):
    def _handoff_record(self, q, reply):
        from .consider import material as role_material

        return decide(q, reply, self.outbox, self.readings, recipe=role_material)


class ConsiderService(Ordered):
    live_engine = ConsiderLane
