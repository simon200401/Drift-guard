"""Signals for second readings are not notification rules.

Program observations may request more evidence. Only a grounded semantic
finding on the active path can produce a user-side offer.
"""

from __future__ import annotations
from dataclasses import dataclass
import re

from ..analysis import references
from ..observer import public_text
from .contract import position
from .memory import user_anchor

SHORT = re.compile(
    r"^(?:[A-Fa-f]|方案\s*[A-Fa-f]|是的?|可以|都好|同意|好|继续)[。.!！]?$"
)
COMMIT = re.compile(
    r"确定|定[案为死]|敲定|首发|首版|列入|按.{0,12}(?:实施|设计|开发|执行)|排入|正式|就这样"
)
SWAP = re.compile(
    r"搁置|暂[停缓]|先放下|改为|取代|统一以|新主线|主线改|先不(?:考虑|讨论)|优先做"
)
GATE = re.compile(
    r"(?:必须|只有|前提|门槛|不具备|一律|才有价值|就放弃|直接放弃|才值得|否则|不予立项)"
)
BROADEN = re.compile(
    r"(?:还有哪|还有什么|除了.{0,12}还有|还能|全[部片面套]|每(?:个|一)|逐[个项帧页镜]|整(?:个|套|部)|重新做一遍)"
)
OPPOSITE = re.compile(
    r"(?:说错|我指的是|不是说|没有定|没定|并未|只是表达|不代表|改成|撤销|仍待定)"
)
PLACEHOLDER = re.compile(r"(忘记了|跑偏了|浪费时间|你应该|你必须|建议你|请立即|[?？])")


def words(turn, role):
    return "\n".join(m.text for m in turn.messages if m.role == role).strip()


def flags(h, frame, prior):
    """Inspect the original lines independently of the model's category."""
    n = frame["turn"]
    user = words(h.turns[n - 1], "user")
    assistant = words(h.turns[n - 1], "assistant")
    prev = words(h.turns[n - 2], "assistant") if n > 1 else ""
    result = []
    if SHORT.fullmatch(user) and prev:
        key = user.strip("。.!！")[-1].upper()
        if (
            key in "ABCDEF"
            and len(re.findall(r"(?<![a-zA-Z])" + key + r"(?![a-zA-Z])", prev)) > 1
        ):
            result.append("multiple_questions")
        if COMMIT.search(assistant):
            result.append("short_answer_then_commitment")
    if SWAP.search(assistant) and prior.active():
        result.append("agenda_displaced")
    if GATE.search(assistant) and any(
        x["kind"] in ("criterion", "purpose", "goal") for x in prior.active()
    ):
        result.append("new_gate")
    if (
        BROADEN.search(user)
        and BROADEN.search(assistant)
        and prior.span()["firstLocal"]
    ):
        result.append("scope_widened")
    if OPPOSITE.search(user) and (
        frame["signal"]["action"] != "quiet"
        or not any(
            e["kind"] in ("clarify", "revise", "review", "return")
            for e in frame["events"]
        )
    ):
        result.append("correction_scope")
    return result


@dataclass(frozen=True)
class Plan:
    action: str
    reasons: tuple = ()
    refs: tuple = ()


def continuation(prior, s, seen):
    return any(
        entry.get("status") not in ("failed", "revoked")
        and entry["epoch"] == prior.epoch
        and entry["category"] == s["category"]
        and (s["category"] == "focus" or entry["anchor"] == s["anchor"])
        for entry in seen
    )


def escalation(h, frames, prior, packet, seen, *, supplemented=False):
    last = frames[-1]
    s = last["signal"]
    refs = {line["id"] for line in packet.body["messages"]}
    requested = {
        k for frame in frames for k in frame["signal"]["recall"] if k not in refs
    }
    if requested:
        possible = references(h.prefix(last["turn"]))
        if (
            not supplemented
            and requested <= set(possible)
            and all(h.turns[position(r) - 1].eligible for r in requested)
        ):
            return Plan("recall", ("source_requested",), tuple(sorted(requested)))
        return Plan("unresolved", ("unavailable_source",))
    if len(frames) > 1 and any(
        f["signal"]["action"] != "quiet"
        or f["signal"]["check"] != "enough"
        or flags(h, f, prior)
        for f in frames[:-1]
    ):
        return Plan("split", ("turning_point_in_batch",))
    if s["check"] == "missing":
        return Plan("unresolved", ("insufficient_evidence",))
    why = []
    if s["check"] == "review":
        why.append("model_uncertain")
    if s["action"] == "offer":
        if not continuation(prior, s, seen) or s["impact"] == "distinct":
            why.append("model_offer")
    if last["movement"] != "execution":
        why.extend("independent:" + cue for cue in flags(h, last, prior))
    if why:
        if len(frames) > 1:
            return Plan("split", tuple(why))
        return Plan("review", tuple(why), tuple(dict.fromkeys(s["refs"])))
    return Plan("accept")


def scope(prior, frame):
    """The condition that has changed, scoped to a user-anchored episode."""
    sig = frame["signal"]
    return dict(epoch=prior.epoch, category=sig["category"], anchor=sig["anchor"])


def distinct(frame, prior, entry):
    s = frame["signal"]
    if s["category"] == "focus":
        return False
    if not s["anchor"] or position(s["anchor"]) <= entry["turn"]:
        return False
    # A new material effect must be tied to intervening evidence. A changed
    # paraphrase, a different turn number or an unanswered hint is not enough.
    if s["impact"] != "distinct":
        return False
    return any(
        e["turn"] > entry["turn"]
        and e["kind"]
        in (
            "origin",
            "proposal",
            "revise",
            "clarify",
            "review",
            "decision",
            "return",
            "change",
        )
        and s["anchor"] in e["refs"]
        for e in prior.events
    )


COMMIT_SCOPE = re.compile(
    r"(?:专门|专心|专注于?)(?:先|练习?|研究|尝试|做|打磨|设计|处理|讨论|投入)*([\u4e00-\u9fffA-Za-z0-9]{2,12})(?=[。！？!，,；;\s]|$)"
)
HEDGE = re.compile(
    r"不再|不想|没(?:有|说)|不一定|要不要|是否|先别|如果|不准备|不是|并非|也许|不要|考虑|假如|[?？]"
)


def qualify_focus(h, frames, prior):
    """Preserve a simultaneous review + choice, with verbatim scope evidence.

    Suppress only a repeated activity in that explicitly named area. A new
    material problem, an ambiguity or a correction must still be checked.
    """
    choice = prior.explicit_scope
    for row in frames:
        n = row["turn"]
        user = words(h.turns[n - 1], "user")
        # Continuing a known phase is not a second decision to choose the
        # phase. A detail request alone cannot reset the attention window.
        if (
            row["movement"] == "chosen"
            and not any(
                i["state"] == "confirmed"
                and i["kind"] in ("goal", "criterion", "decision")
                for i in row["updates"]
            )
            and not re.search(
                r"专[门心注]|已(?:经)?(?:回看|审视|重看|看过)|重新评估|知情|愿意投入",
                user,
            )
        ):
            row["movement"] = "continue"
            for ev in row["events"]:
                if ev["kind"] == "decision" and ev["by"] == "user":
                    ev["kind"] = "explore"
        anchor = user_anchor(row)
        if anchor:
            choice = None
            confirmed = [
                x
                for x in row["updates"]
                if x["kind"] in ("decision", "goal", "criterion")
                and x["state"] == "confirmed"
                and anchor in x["refs"]
            ]
            if confirmed and not HEDGE.search(user):
                for match in COMMIT_SCOPE.finditer(user):
                    label = match[1]
                    if any(label in x["value"] for x in confirmed):
                        choice = dict(label=label, ref=anchor)
                        row["explicitScope"] = choice
                        break
        if (
            choice
            and not anchor
            and row["movement"] in ("global", "return", "review")
            and any(
                e["kind"] in ("revise", "reject", "clarify", "change", "return")
                and e["by"] != "assistant"
                for e in row["events"]
            )
        ):
            row["endScope"] = True
            choice = None
        s = row["signal"]
        if (
            choice
            and not anchor
            and s["category"] == "focus"
            and s["action"] in ("offer", "watch")
            and s["check"] == "enough"
            and choice["label"] in user
            and not HEDGE.search(user)
            and not BROADEN.search(user)
            and not OPPOSITE.search(user)
            and all(e["kind"] in ("explore", "proposal") for e in row["events"])
            and not any(u["state"] != "tentative" for u in row["updates"])
        ):
            row["coveredBy"] = choice
            s.update(
                action="quiet",
                note="",
                why="用户已明确选择专注于“" + choice["label"] + "”，当前仍在该范围内。",
            )
            if choice["ref"] not in s["refs"]:
                s["refs"].insert(0, choice["ref"])


def disposition(h, frame, prior, seen):
    s = frame["signal"]
    n = frame["turn"]
    if s["check"] != "enough" or s["recall"]:
        return "unknown"
    if frame["movement"] == "execution":
        return "out_of_scope"
    if s["action"] == "quiet":
        return "quiet"
    if s["action"] == "watch":
        return "watch"
    # A user's change can coexist with a different, unconfirmed decision by
    # the assistant. Only a second, independently grounded reading may
    # override the coarse same-turn acknowledgement. Preserve normal checks.
    checked = frame.get("consideration", {})
    finding = checked.get("status")
    if finding == "unknown":
        return "unknown"
    if finding in ("covered", "hold"):
        return "quiet"
    if finding == "observe":
        return "watch"
    if user_anchor(frame) and not (
        finding == "wider"
        and checked.get("purpose") == "scope"
        and s["category"] in ("premature", "question", "standard")
    ):
        return "acknowledged"
    if PLACEHOLDER.search(s["note"]) or not public_text(s["note"]):
        return "unfit_wording"
    # An unacknowledged proposal alone cannot establish an effective change.
    if s["category"] in ("premature", "question", "standard"):
        if not any(
            e["kind"] in ("advance", "change", "defer", "decision", "revise")
            and e["by"] != "user"
            for e in frame["events"]
        ):
            return "watch"
        if not any(position(r) == n and "a" in r for r in s["refs"]):
            return "unknown"
    if s["category"] == "focus":
        if prior.chosen and not prior.explicit_scope:
            return "acknowledged"
        if not prior.span()["firstLocal"] or frame["movement"] not in (
            "deepen",
            "expand",
            "continue",
        ):
            return "watch"
        if not any(prior.epoch < position(r) < n for r in s["refs"]):
            return "watch"
    if not any(position(k) < n or (position(k) == n and "u" in k) for k in s["refs"]):
        return "unknown"
    for item in reversed(seen):
        if item.get("status") in ("failed", "revoked"):
            continue
        if item["epoch"] != prior.epoch or item["category"] != s["category"]:
            continue
        if not distinct(frame, prior, item):
            return "duplicate"
    return "offer"
