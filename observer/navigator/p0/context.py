"""Build bounded model inputs. Full raw records remain local and addressable."""

from __future__ import annotations
import re
from collections import Counter
import json
from ..analysis import references, AnalysisError
from .contract import Packet, position, norm

MAX_CONTEXT = 14000
MAX_BATCH = 4
BOUNDARY = re.compile(
    r"(?:说错|更正|纠正|原意|改[成选为用]|取消|收回|澄清|并没|从未|确定选|暂缓|回到|重新审|重看|看过整体|另一个问题|没定|不是说|只表示|只是|不再|接下来|先放下|放弃|换个问题)",
    re.I,
)


def compact(x):
    return len(json.dumps(x, ensure_ascii=False, separators=(",", ":")))


def terms(text):
    s = norm(text)
    return {s[i : i + 2] for i in range(len(s) - 1)} | set(re.findall(r"[a-z0-9]+", s))


def sensitive(turn):
    text = " ".join(m.text for m in turn.messages if m.role == "user").strip()
    return len(text) <= 6 or bool(BOUNDARY.search(text))


def batch_end(h, start, max_batch=MAX_BATCH, char_limit=MAX_CONTEXT):
    """1-based inclusive. Short answers, corrections and uncertain boundaries are read separately."""
    if not 1 <= start <= len(h.turns):
        raise ValueError("invalid span")
    end = start
    size = 0
    for n in range(start, min(len(h.turns), start + max_batch - 1) + 1):
        turn = h.turns[n - 1]
        if not turn.eligible:
            break
        if sensitive(turn):
            return max(start, n - 1)
        size += sum(len(m.text) for m in turn.messages)
        if n > start and size > char_limit // 3:
            break
        end = n
    return end


def packet(
    h,
    memory,
    start,
    end,
    *,
    level="light",
    force=(),
    limit=MAX_CONTEXT,
    omit=(),
    independent=False,
):
    if level not in ("light", "deep") or end < start or end > len(h.turns):
        raise AnalysisError("不合法的分析范围")
    if memory.last_turn >= start:
        raise AnalysisError("分析上下文包含未来记录")
    if any(not t.eligible for t in h.turns[start - 1 : end]):
        raise AnalysisError("本次问答未完成")
    removed = set(omit)
    raw = {
        k: m
        for k, m in references(h.prefix(end)).items()
        if position(k) not in removed and h.turns[position(k) - 1].eligible
    }
    target = [r for r in raw if position(r) >= start]
    if not target:
        raise AnalysisError("找不到可用原文")
    query = terms(" ".join(raw[k].text for k in target))

    def similarity(text):
        return len(terms(text) & query)

    ranking = sorted(
        memory.active(),
        key=lambda f: (
            f["state"] in ("open", "confirmed", "paused"),
            similarity(f["slot"] + " " + f["value"]),
            f["turn"],
        ),
        reverse=True,
    )
    # Prefer the purpose and last review, then choice/standard evidence with a question match.
    order = []
    if memory.origin:
        order.append(memory.facts[memory.origin])
    order.extend(ranking)
    facts = []
    known = set()
    for item in order:
        if item["id"] in known or item["until"] is not None:
            continue
        clean = {
            k: item[k]
            for k in ("id", "slot", "kind", "state", "value", "refs", "depends")
        }
        if compact(facts) + compact(clean) > limit // 4:
            continue
        known.add(clean["id"])
        facts.append(clean)
    recent = []
    for e in reversed(memory.events):
        summary = {k: e[k] for k in ("turn", "title", "kind", "topics", "refs")}
        if compact(recent) + compact(summary) > limit // 8 or len(recent) >= 9:
            break
        recent.insert(0, summary)
    span = memory.span()
    view = dict(
        analyze=list(range(start, end + 1)),
        facts=facts,
        recent=recent,
        attention=span,
        holes=sorted(n for n in removed if n < start)[-12:],
        messages=[],
    )
    if not independent:
        view["watch"] = [
            dict(category=k, anchor=v["anchor"], since=v["since"], refs=v["refs"][-5:])
            for k, v in sorted(memory.pending.items())
        ]
    # The high-tier reviewer never sees the low-tier verdict, generated
    # reminder, user feedback or delivery history.
    selected = {}

    def include(ref, required=False):
        if ref in selected:
            return
        if ref not in raw:
            if required:
                raise AnalysisError("回溯位置缺少可信原文")
            return
        line = dict(id=ref, role=raw[ref].role, text=raw[ref].text)
        if compact(view) + compact(line) + 2 > limit:
            if required:
                raise AnalysisError("必要原文超出上下文预算，不能截断后判断")
            return
        view["messages"].append(line)
        selected[ref] = line

    # Mandatory supporting context is never silently truncated.
    for ref in target:
        include(ref, True)
    for ref in force:
        include(ref, True)
    if start > 1 and sensitive(h.turns[start - 1]):
        for ref in raw:
            if position(ref) == start - 1:
                include(ref, True)
    if memory.origin:
        for ref in memory.facts[memory.origin]["refs"]:
            include(ref)
    for ref in (memory.last_review, memory.chosen):
        include(ref)
    for ref in raw:
        if position(ref) == start - 1:
            include(ref)
    for key in ("firstLocal", "latest"):
        for ref in (span[key] or {}).get("refs", []):
            include(ref)
    for entry in memory.pending.values():
        include(entry["anchor"])
        for ref in entry["refs"][-4:]:
            include(ref)
    priority = []
    for f in facts:
        for ref in f["refs"]:
            priority.append(ref)
    # Recurring stock assistant wording must not crowd out an earlier
    # question that the user is now revisiting.
    user_words = terms(" ".join(raw[r].text for r in target if raw[r].role == "user"))
    keysets = {r: terms(raw[r].text) for r in raw if position(r) < start}
    frequency = Counter(t for tokens in keysets.values() for t in tokens if t in query)

    def relevance(r):
        return (
            sum(
                (2 if t in user_words else 1) / frequency[t]
                for t in sorted(keysets[r] & query)
            ),
            position(r),
        )

    older = sorted(
        (k for k in raw if position(k) < start and k not in selected),
        key=relevance,
        reverse=True,
    )
    # Recall older source pairs together to preserve the option a short answer addressed.
    for ref in older[:3] + priority[:14]:
        if ref not in raw:
            continue
        include(ref)
        for other in raw:
            if position(other) == position(ref):
                include(other)
    for ref in reversed(raw):
        if position(ref) >= start - 4:
            include(ref)
    for ref in priority + older[:16]:
        include(ref)
    view["messages"] = [selected[r] for r in raw if r in selected]
    if compact(view) > limit:
        raise AnalysisError("上下文过长")
    return Packet(level, view)
